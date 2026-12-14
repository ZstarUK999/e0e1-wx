"""macOS 微信 WMPF（WeChatAppEx Framework）偏移检测（arm64，纯静态、只读）。

tools/hook.js 的 darwin 分支需要几个相对 WeChatAppEx Framework 基址的偏移：
  LoadStartHookOffset   AppletIndexContainer::OnLoadStart（第一处，强开调试）所在函数
  LoadStartHookOffset2  OnLoadStart（最后一处，改场景值）所在函数
  CDPFilterHookOffset   devtools_message_filter_applet_webview.cc 里的发送过滤函数
  ResourceCachePolicyHookOffset  引用 WAPCAdapterAppIndex.js 的函数（可选）

这些函数没有导出符号，但都会引用固定的日志/源码路径字符串。本脚本的做法：
  1. 从 universal 二进制里取出 arm64 切片，解析段/节与 LC_FUNCTION_STARTS；
  2. 在 __TEXT 的字符串节里按锚点子串定位字符串地址；
  3. 扫 __text 的 ADRP+ADD 指令对，找出"谁引用了这个字符串"；
  4. 把引用点落到它所在函数的起始地址，换算成相对镜像基址的偏移。

不挂钩子、不改内存、不写目标文件；只读目标二进制，结果打印/写 JSON。
Frida 17 去掉了 enumerate_modules，这个脚本根本不连进程，纯看磁盘上的二进制。

用法（Mac）：
    python3 tools/mac_offset_detect.py \
        "/Applications/WeChat.app/Contents/MacOS/WeChatAppEx.app/Contents/Frameworks/WeChatAppEx Framework.framework/Versions/C/WeChatAppEx Framework" \
        --version 16512 --out tools/config/mac/addresses.16512.json
"""
from __future__ import annotations

import argparse
import bisect
import json
import struct
import sys
from pathlib import Path

# ── 常量 ──
FAT_MAGIC = 0xCAFEBABE
FAT_MAGIC_64 = 0xCAFEBABF
MH_MAGIC_64 = 0xFEEDFACF
CPU_ARCH_ABI64 = 0x01000000
CPU_TYPE_ARM64 = CPU_ARCH_ABI64 | 12
LC_SEGMENT_64 = 0x19
LC_FUNCTION_STARTS = 0x26

# 要找的函数，各自的锚点字符串（按子串匹配，大小写敏感）。
ANCHORS = {
    "LoadStart": "AppletIndexContainer::OnLoadStart",
    "CDPFilter": "devtools_message_filter_applet_webview.cc",
    "ResourceCachePolicy": "WAPCAdapterAppIndex.js",
}


def read_arm64_slice(data: bytes) -> tuple[bytes, int]:
    """从（可能是 fat 的）二进制里取 arm64 切片，返回 (切片字节, 切片在文件里的偏移)。"""
    magic = struct.unpack_from(">I", data, 0)[0]
    if magic in (FAT_MAGIC, FAT_MAGIC_64):
        wide = magic == FAT_MAGIC_64
        count = struct.unpack_from(">I", data, 4)[0]
        pos = 8
        for _ in range(count):
            if wide:
                cputype, _sub, offset, size = struct.unpack_from(">IIQQ", data, pos)[:4]
                pos += 32
            else:
                cputype, _sub, offset, size, _align = struct.unpack_from(">IIIII", data, pos)
                pos += 20
            if cputype == CPU_TYPE_ARM64:
                return data[offset:offset + size], offset
        raise SystemExit("找不到 arm64 切片")
    thin = struct.unpack_from("<I", data, 0)[0]
    if thin == MH_MAGIC_64:
        return data, 0
    raise SystemExit(f"无法识别的二进制 magic=0x{magic:08x}")


def parse_macho(slice_bytes: bytes) -> dict:
    """解析 arm64 Mach-O 切片：段/节、__text 区间、字符串节、函数起始表。"""
    if struct.unpack_from("<I", slice_bytes, 0)[0] != MH_MAGIC_64:
        raise SystemExit("arm64 切片不是 Mach-O 64 header")
    ncmds = struct.unpack_from("<I", slice_bytes, 16)[0]
    pos = 32  # mach_header_64 之后
    image_base = None
    text_section = None       # (vmaddr, fileoff, size)
    string_sections = []      # [(vmaddr, fileoff, size)]
    func_starts_cmd = None    # (dataoff, datasize)

    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", slice_bytes, pos)
        if cmd == LC_SEGMENT_64:
            segname = slice_bytes[pos + 8:pos + 24].split(b"\x00")[0].decode("ascii", "replace")
            vmaddr, _vmsize, _fileoff, _filesize = struct.unpack_from("<QQQQ", slice_bytes, pos + 24)
            nsects = struct.unpack_from("<I", slice_bytes, pos + 64)[0]
            if segname == "__TEXT":
                image_base = vmaddr
            sect_pos = pos + 72
            for _s in range(nsects):
                sectname = slice_bytes[sect_pos:sect_pos + 16].split(b"\x00")[0].decode("ascii", "replace")
                s_addr, s_size = struct.unpack_from("<QQ", slice_bytes, sect_pos + 32)
                s_off = struct.unpack_from("<I", slice_bytes, sect_pos + 48)[0]
                s_flags = struct.unpack_from("<I", slice_bytes, sect_pos + 64)[0]
                if sectname == "__text":
                    text_section = (s_addr, s_off, s_size)
                # 字符串节：__cstring / __const / 任何 CSTRING 类型(S_CSTRING_LITERALS=0x2)。
                if sectname in ("__cstring", "__const", "__objc_methname", "__gcc_except_tab") \
                        or (s_flags & 0xff) == 0x2:
                    string_sections.append((s_addr, s_off, s_size))
                sect_pos += 80
        elif cmd == LC_FUNCTION_STARTS:
            dataoff, datasize = struct.unpack_from("<II", slice_bytes, pos + 8)
            func_starts_cmd = (dataoff, datasize)
        pos += cmdsize

    if image_base is None or text_section is None or func_starts_cmd is None:
        raise SystemExit(f"缺少必要信息 image_base={image_base} text={text_section} funcs={func_starts_cmd}")

    func_vmaddrs = decode_function_starts(slice_bytes, func_starts_cmd, image_base)
    return {
        "image_base": image_base,
        "text": text_section,
        "strings": string_sections,
        "funcs": func_vmaddrs,
    }


def decode_function_starts(data: bytes, cmd: tuple[int, int], image_base: int) -> list[int]:
    """LC_FUNCTION_STARTS 是 ULEB128 增量，首项相对 image_base，返回升序 vmaddr 列表。"""
    dataoff, datasize = cmd
    blob = data[dataoff:dataoff + datasize]
    result = []
    addr = image_base
    i = 0
    first = True
    while i < len(blob):
        value = 0
        shift = 0
        while True:
            byte = blob[i]
            i += 1
            value |= (byte & 0x7F) << shift
            if not (byte & 0x80):
                break
            shift += 7
        if first and value == 0:
            # 极少数实现首项为 0，跳过。
            first = False
            continue
        addr += value
        result.append(addr)
        first = False
    return result


def find_strings(data: bytes, string_sections: list, needle: str) -> list[int]:
    """在字符串节里找包含 needle 的 C 字符串，返回它们的 vmaddr（字符串起始）。"""
    target = needle.encode("utf-8")
    hits = []
    for vmaddr, fileoff, size in string_sections:
        blob = data[fileoff:fileoff + size]
        start = 0
        while True:
            idx = blob.find(target, start)
            if idx < 0:
                break
            # 回退到这条 C 字符串的起始（上一个 \0 之后）。
            str_start = blob.rfind(b"\x00", 0, idx) + 1
            hits.append(vmaddr + str_start)
            start = idx + len(target)
    return sorted(set(hits))


def scan_adrp_add_xrefs(data: bytes, text: tuple[int, int, int], targets: set[int]) -> dict[int, list[int]]:
    """扫 __text 的 ADRP(+ADD) 指令对，返回 {目标字符串vmaddr: [引用指令vmaddr, ...]}。

    只跟踪"最近一次 ADRP 写到某寄存器"，遇到 ADD(sh=0, Rn=该寄存器) 就算一次页内取址。
    字符串引用几乎都是 ADRP+ADD，不处理 LDR 变体（够用）。
    """
    text_vmaddr, text_off, text_size = text
    reg_page = [None] * 32   # 每个寄存器最近 ADRP 得到的页基址
    found: dict[int, list[int]] = {t: [] for t in targets}
    count = text_size // 4
    mv = memoryview(data)[text_off:text_off + count * 4]
    words = struct.unpack(f"<{count}I", mv)
    for index, word in enumerate(words):
        # ADRP: (word & 0x9f000000) == 0x90000000
        if (word & 0x9F000000) == 0x90000000:
            rd = word & 0x1F
            immlo = (word >> 29) & 0x3
            immhi = (word >> 5) & 0x7FFFF
            imm = (immhi << 2) | immlo
            if imm & (1 << 20):            # 21 位符号扩展
                imm -= (1 << 21)
            pc = text_vmaddr + index * 4
            reg_page[rd] = (pc & ~0xFFF) + (imm << 12)
            continue
        # ADD (立即数, 64 位): (word & 0xff800000) == 0x91000000
        if (word & 0xFF800000) == 0x91000000:
            sh = (word >> 22) & 0x1
            if sh:
                continue
            rn = (word >> 5) & 0x1F
            base = reg_page[rn]
            if base is None:
                continue
            imm12 = (word >> 10) & 0xFFF
            addr = base + imm12
            if addr in found:
                found[addr].append(text_vmaddr + index * 4)
    return found


def func_of(func_vmaddrs: list[int], addr: int) -> int | None:
    """引用指令所在函数的起始 vmaddr（最大的 <= addr 的函数起始）。"""
    pos = bisect.bisect_right(func_vmaddrs, addr) - 1
    return func_vmaddrs[pos] if pos >= 0 else None


def main() -> int:
    parser = argparse.ArgumentParser(description="macOS 微信 WMPF arm64 偏移检测（只读）")
    parser.add_argument("binary", help="WeChatAppEx Framework 二进制路径")
    parser.add_argument("--version", type=int, required=True, help="WMPF 版本号（写进配置）")
    parser.add_argument("--struct-offset", type=int, default=1376,
                        help="场景劫持结构偏移，默认沿用 17078 的 1376（待实测核对）")
    parser.add_argument("--out", type=Path, help="写出 addresses.{version}.json")
    args = parser.parse_args()

    data = Path(args.binary).read_bytes()
    slice_bytes, _slice_off = read_arm64_slice(data)
    info = parse_macho(slice_bytes)
    image_base = info["image_base"]
    print(f"image_base=0x{image_base:x}  __text={info['text'][2]} 字节  函数数={len(info['funcs'])}")

    # 收集每个锚点的字符串地址。
    anchor_strings = {}
    all_targets = set()
    for name, needle in ANCHORS.items():
        addrs = find_strings(slice_bytes, info["strings"], needle)
        anchor_strings[name] = addrs
        all_targets.update(addrs)
        print(f"[字符串] {name}: {needle!r} -> {len(addrs)} 处: " +
              ", ".join(f"0x{a:x}" for a in addrs[:8]))

    if not all_targets:
        print("没有找到任何锚点字符串，可能是子串写法或节类型不同；请把 strings 节清单发回。")
        return 1

    xrefs = scan_adrp_add_xrefs(slice_bytes, info["text"], all_targets)

    # 每个锚点 -> 引用它的函数集合（去重，升序）。
    report: dict[str, list[int]] = {}
    for name, addrs in anchor_strings.items():
        funcs = set()
        for str_addr in addrs:
            for ref in xrefs.get(str_addr, []):
                start = func_of(info["funcs"], ref)
                if start is not None:
                    funcs.add(start)
        report[name] = sorted(funcs)
        print(f"[引用函数] {name}: " +
              (", ".join(f"0x{(f - image_base):x}" for f in report[name]) or "（无，可能字符串没被 ADRP+ADD 直接引用）"))

    # 按 hook.js darwin 分支的约定拼配置：
    #   LoadStartHookOffset  = OnLoadStart 第一处函数（地址最小）
    #   LoadStartHookOffset2 = OnLoadStart 最后一处函数（地址最大）
    load_funcs = report.get("LoadStart", [])
    cdp_funcs = report.get("CDPFilter", [])
    cache_funcs = report.get("ResourceCachePolicy", [])

    def off(vmaddr: int) -> str:
        return f"0x{(vmaddr - image_base):X}"

    arm64_cfg: dict[str, object] = {}
    notes = []
    if load_funcs:
        arm64_cfg["LoadStartHookOffset"] = off(load_funcs[0])
        arm64_cfg["LoadStartHookOffset2"] = off(load_funcs[-1])
        arm64_cfg["StructOffset"] = args.struct_offset
        if len(load_funcs) == 1:
            notes.append("OnLoadStart 只找到 1 个函数，LoadStartHookOffset 与 Offset2 相同，需人工核对")
    else:
        notes.append("未定位 OnLoadStart 函数")
    if cdp_funcs:
        arm64_cfg["CDPFilterHookOffset"] = off(cdp_funcs[0])
        if len(cdp_funcs) > 1:
            notes.append(f"CDPFilter 命中多个函数，默认取最小地址，候选：{[off(f) for f in cdp_funcs]}")
    else:
        notes.append("未定位 CDP 过滤函数")
    if cache_funcs:
        arm64_cfg["ResourceCachePolicyHookOffset"] = off(cache_funcs[0])

    config = {"Version": args.version, "Arch": {"arm64": arm64_cfg}}
    print("\n=== 生成的配置（偏移为十六进制，待挂钩实测验证）===")
    print(json.dumps(config, ensure_ascii=False, indent=2))
    if notes:
        print("\n注意：")
        for note in notes:
            print(" - " + note)

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n已写入 {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
