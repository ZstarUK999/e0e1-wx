/*
 * WMPF 偏移自动检测（macOS，arm64 + x86_64）
 *
 * 对应 tools/wmpf_autodetect/win32.js，但 Mac 版 WMPF 的布局与 Windows 不同：
 * 它走 hook.js 的 darwin 链路（LoadStartHookOffset + LoadStartHookOffset2 + StructOffset），
 * 而不是 Windows 的 MiniAppConfigStructOffsets。
 *
 * Mac 4.x 实测布局（WeChat 4.1.1 / WMPF 2.3.4.16512）：
 *   AppletIndexContainer::OnLoadStart          日志锚点 "[Perf] AppletIndexContainer::OnLoadStart"
 *   DevToolsWebSocketServer::Start             锚点 "create webview devtools failed."
 *   SendToClientFilter                         锚点 "SendToClientFilter" + devtools_message_filter_applet_webview.cc
 *
 *   Start 入口的放行条件（两个架构完全同构）：
 *     x8 = [arg0 + 8]
 *     [x8 + StructOffset] -> [+16] -> cmp field[+488], #1101   (scene)
 *     cmp byte[arg0 + RemoteDebugByteOffset], #1              (remote debug 开关)
 *   其中 StructOffset 在两个架构上都是 0x538（旧版 Mac 是 1376，所以不能写死）。
 *   websocket 地址是 std::string：[x8 + 0x568] 起 23 字节内联，第 23 字节是长度/SSO 标记；
 *   Mac 的默认值就是 ws://localhost:9421，与 package/devtools/constants.py 的 DEBUG_PORT 一致，
 *   所以这条链路不需要改写 url。
 *
 * 校验失败直接抛错，不写可疑配置：
 *   1. OnLoadStart 必须直接调用 Start
 *   2. Start 里必须能恢复出四环指针链与 remote-debug 字节
 *   3. SendToClientFilter 必须包含 [reg+8] 与 #6 的相等比较
 *
 * 用法：frida 挂到 Mac 的 WeChatAppEx 主进程，加载本脚本，
 *       等待 send({type:"wmpf-offsets", config}) 或 send({type:"wmpf-offsets-error", error})。
 */

"use strict";

const RESULT_MESSAGE = "wmpf-offsets";
const ERROR_MESSAGE = "wmpf-offsets-error";

const MODULE_NAME = "WeChatAppEx Framework";
const SCENE_VALUE = 1101;        // 0x44d
const SCENE_OFFSET = 488;        // 0x1e8
const CHAIN_MIDDLE_OFFSET = 16;  // 0x10

const toHex = (value) => `0x${value.toString(16)}`;
const offsetOf = (module, address) => address.sub(module.base).toUInt32();
// JS 位运算返回有符号 32 位整数：0xf0026f08 & 0x9f000000 会得到负数，
// 所以任何掩码比较都先过一遍 u32，否则永远匹配不上。
const u32 = (value) => value >>> 0;
const asciiPattern = (value) =>
    Array.from(value).map((c) => c.charCodeAt(0).toString(16).padStart(2, "0")).join(" ");

const findSection = (module, name) => {
    const section = module.enumerateSections().find((item) => item.name === name);
    if (section === undefined) {
        throw new Error(`${name} section not found in ${module.name}`);
    }
    return section;
};

// ── 字符串锚点 ──

// 编译器会把源码路径合并进更长的字符串，引用可能指向该字符串的任意前缀。
const containingRanges = (module, value) => {
    const section = findSection(module, "__cstring");
    const ranges = [];
    for (const match of Memory.scanSync(section.address, section.size, asciiPattern(value))) {
        let start = match.address;
        for (let step = 0; step < 4096 && start.compare(section.address) > 0; step++) {
            if (start.sub(1).readU8() === 0) break;
            start = start.sub(1);
        }
        ranges.push({
            start: offsetOf(module, start),
            end: offsetOf(module, match.address.add(value.length - 1)),
        });
    }
    return ranges;
};

const targetMatches = (target, ranges) =>
    ranges.some((range) => target >= range.start && target <= range.end);

// ── arm64：ADRP + ADD/LDR 配对 ──

// Frida 的 Memory.scanSync 不支持 ?? 通配，所以这里把 __text 按 4 字节读出来
// 直接遍历 32 位字（离线原型已验证：34M 字量级在 180s 超时内可以跑完）。
const arm64Xrefs = (module, targets) => {
    const text = findSection(module, "__text");
    // __text 的起始 vmaddr 通常不是 0（4.1.1 上是 0x4000）；
    // 下面的 ADRP 页计算用 __text 内偏移，字符串区间却相对模块基址，必须补上这个差。
    const textOffset = offsetOf(module, text.address);
    const hits = {};
    for (const name of Object.keys(targets)) hits[name] = new Set();

    const record = (value, address) => {
        for (const name of Object.keys(targets)) {
            if (targetMatches(value, targets[name])) hits[name].add(address);
        }
    };

    const chunkBytes = 1 << 20;
    for (let chunk = 0; chunk < text.size; chunk += chunkBytes) {
        const size = Math.min(chunkBytes, text.size - chunk);
        const buffer = text.address.add(chunk).readByteArray(size);
        if (buffer === null) continue;
        const words = new Uint32Array(buffer);
        for (let index = 0; index < words.length; index++) {
            const word = words[index];
            // JS 的 & 返回有符号 32 位整数，必须转回无符号再和正数常量比较。
            if (u32(word & 0x9f000000) !== 0x90000000) continue;
            const address = chunk + index * 4;
            const immlo = (word >>> 29) & 3;
            const immhi = (word >>> 5) & 0x7ffff;
            let imm = (immhi << 2) | immlo;
            if (imm & (1 << 20)) imm -= 1 << 21;
            const pointer = text.address.add(address);
            let reg = word & 0x1f;
            let acc = textOffset + (address & ~0xfff) + imm * 0x1000;

            for (let step = 1; step <= 4; step++) {
                if (index + step >= words.length) break;
                const next = words[index + step];
                const opcode = u32(next & 0xff800000);
                // ADD (immediate)：32/64 位两种编码
                if (opcode === 0x91000000 || opcode === 0x11000000) {
                    if (((next >>> 5) & 0x1f) !== reg) break;
                    const imm12 = (next >>> 10) & 0xfff;
                    const shift = (next >>> 22) & 3;
                    acc += imm12 * (shift === 1 ? 0x1000 : 1);
                    reg = next & 0x1f;
                    record(acc, pointer);
                    continue;
                }
                // LDR (unsigned offset)
                if (u32(next & 0xffc00000) === 0xf9400000) {
                    if (((next >>> 5) & 0x1f) === reg) {
                        record(acc + ((next >>> 10) & 0xfff) * 8, pointer);
                    }
                    break;
                }
                break;
            }
        }
    }
    return hits;
};

// ── x86_64：RIP 相对 LEA ──

const x64Xrefs = (module, targets) => {
    const text = findSection(module, "__text");
    const base = module.base;
    const hits = {};
    for (const name of Object.keys(targets)) hits[name] = new Set();

    for (const pattern of ["48 8d", "4c 8d"]) {
        for (const match of Memory.scanSync(text.address, text.size, pattern)) {
            try {
                if (match.address.add(7).compare(text.address.add(text.size)) > 0) continue;
                // mod=00, r/m=101 才是 RIP 相对寻址。
                if ((match.address.add(2).readU8() & 0xc7) !== 0x05) continue;
                const instruction = offsetOf(module, match.address);
                const target = instruction + 7 + match.address.add(3).readS32();
                for (const name of Object.keys(targets)) {
                    if (targetMatches(target, targets[name])) hits[name].add(match.address);
                }
            } catch (_) {
                // 与不可读页竞争时跳过。
            }
        }
    }
    void base;
    return hits;
};

// ── 函数起始点：Mach-O 没有 .pdata，用前导模式回溯 ──

const arm64Prologue = (word) =>
    u32(word & 0xffc07fff) === 0xa9807bfd ||   // stp x29, x30, [sp, #-imm]!
    u32(word & 0xffc003ff) === 0xd10003ff ||   // sub sp, sp, #imm
    word === 0xd503237f;                       // pacibsp

const arm64FunctionStart = (module, address, limit = 0x4000) => {
    const floor = address.sub(limit).compare(module.base) < 0 ? module.base : address.sub(limit);
    let current = address;
    while (current.compare(floor) >= 0) {
        if (arm64Prologue(current.readU32())) return current;
        current = current.sub(4);
    }
    return null;
};

const x64FunctionStart = (module, address, limit = 0x4000) => {
    const floor = address.sub(limit).compare(module.base) < 0 ? module.base : address.sub(limit);
    const bytes = floor.readByteArray(address.sub(floor).toUInt32());
    if (bytes === null) return null;
    const view = new Uint8Array(bytes);
    const sequences = [
        [0x55, 0x48, 0x89, 0xe5],          // push rbp; mov rbp, rsp
        [0xf3, 0x0f, 0x1e, 0xfa, 0x55],    // endbr64; push rbp
    ];
    let best = -1;
    for (const sequence of sequences) {
        for (let index = 0; index + sequence.length <= view.length; index++) {
            let ok = true;
            for (let byte = 0; byte < sequence.length; byte++) {
                if (view[index + byte] !== sequence[byte]) { ok = false; break; }
            }
            if (ok && index + sequence.length <= view.length && index > best) best = index;
        }
    }
    return best < 0 ? null : floor.add(best);
};

const functionStart = (module, arch, address) =>
    arch === "arm64" ? arm64FunctionStart(module, address) : x64FunctionStart(module, address);

// ── 指令遍历工具（用操作数，不用 opStr：capstone 对小立即数会打成十进制） ──

const disassemble = (start, limit) => {
    const instructions = [];
    let address = start;
    const end = start.add(limit);
    while (address.compare(end) < 0) {
        let instruction;
        try {
            instruction = Instruction.parse(address);
        } catch (_) {
            break;
        }
        if (instruction.size <= 0) break;
        instructions.push(instruction);
        if (instruction.mnemonic === "ret") break;
        address = address.add(instruction.size);
    }
    return instructions;
};

const operand = (instruction, index) =>
    Array.isArray(instruction.operands) ? instruction.operands[index] : undefined;

const regName = (instruction, index) => {
    const value = operand(instruction, index);
    return value !== undefined && value.type === "reg" ? value.value : null;
};

const memOf = (instruction, index) => {
    const value = operand(instruction, index);
    return value !== undefined && value.type === "mem" ? value.value : null;
};

// Frida 的 imm 操作数是 UInt64 对象，String() 得到 "1101" 这样的文本，
// 直接和数字比较永远不相等。统一转成 Number（这里的立即数都远小于 2^53）。
const immOf = (instruction, index) => {
    const value = operand(instruction, index);
    if (value === undefined || value.type !== "imm") return null;
    const number = Number(String(value.value));
    return Number.isFinite(number) ? number : null;
};

const branchTarget = (instruction) => {
    if (instruction.mnemonic !== "bl" && instruction.mnemonic !== "call") return null;
    const immediate = immOf(instruction, 0);
    return immediate === null ? null : ptr(immediate.toString());
};

const callsTarget = (instructions, target) =>
    instructions.some((instruction) => {
        const value = branchTarget(instruction);
        return value !== null && value.compare(target) === 0;
    });

// ── 结构体布局恢复 ──

// 收集“把内存读进寄存器”的指令，供指针链回溯与字节字段识别使用。
// 注意 Frida 的 x86 mem 操作数不带 size 字段，不能靠 memory.size 判断位宽，
// 只能看助记符：mov 为 64 位（x64），ldr 为指针（arm64），ldrb 为字节。
const collectLoads = (instructions) => {
    const loads = [];
    for (let index = 0; index < instructions.length; index++) {
        const instruction = instructions[index];
        const dest = regName(instruction, 0);
        if (dest === null) continue;
        const memory = memOf(instruction, 1);
        if (memory === null) continue;
        if (memory.index !== undefined && memory.index !== null && memory.index !== "invalid") continue;
        const mnemonic = instruction.mnemonic;
        if (mnemonic === "ldr") {
            loads.push({ index, dest, base: memory.base, disp: Number(memory.disp), byte: false });
        } else if (mnemonic === "ldrb") {
            loads.push({ index, dest, base: memory.base, disp: Number(memory.disp), byte: true });
        } else if (mnemonic === "mov") {
            loads.push({ index, dest, base: memory.base, disp: Number(memory.disp), byte: false });
        } else if (mnemonic === "movzx") {
            loads.push({ index, dest, base: memory.base, disp: Number(memory.disp), byte: true });
        }
    }
    return loads;
};

// 从「cmp 用到的寄存器」沿 load 链回溯到参数寄存器。
// before 是 cmp 的下标：只能看它之前的 load，否则会跳到函数后半段不相干的指令上。
const chainFrom = (loads, reg, before, expected) => {
    const offsets = [];
    let base = reg;
    let cursor = loads.length;
    for (let depth = 0; depth < 8; depth++) {
        let found = -1;
        for (let index = cursor - 1; index >= 0; index--) {
            if (loads[index].index >= before) continue;
            if (loads[index].dest === base) { found = index; break; }
        }
        if (found < 0) break;
        offsets.push(loads[found].disp);
        base = loads[found].base;
        cursor = found;
    }
    return offsets.length === expected ? { offsets, base } : null;
};

// arm64：cmp 只能对寄存器，所以 scene 是「ldr w?,[?,#488] + cmp w?,#1101」；
// x64：cmp 直接对内存，所以是「cmp dword ptr [?+488], 0x44d」。
const recoverLayout = (instructions, arch) => {
    const loads = collectLoads(instructions);
    const result = { argRegister: arch === "arm64" ? "x0" : "rdi", structOffset: null, debugByteOffset: null };

    for (let index = 0; index < instructions.length; index++) {
        const instruction = instructions[index];
        if (instruction.mnemonic !== "cmp") continue;

        // scene 守卫
        const immediateRight = immOf(instruction, 1);
        const immediateLeft = immOf(instruction, 0);
        const value = immediateRight !== null ? immediateRight : immediateLeft;
        if (value === SCENE_VALUE && result.structOffset === null) {
            const memory = memOf(instruction, 0) || memOf(instruction, 1);
            if (memory !== null && Number(memory.disp) === SCENE_OFFSET) {
                const chain = chainFrom(loads, memory.base, index, 3);
                if (chain !== null && chain.base === result.argRegister && chain.offsets[0] === CHAIN_MIDDLE_OFFSET) {
                    result.structOffset = chain.offsets[1];
                }
            } else {
                const register = regName(instruction, 0) || regName(instruction, 1);
                const chain = register === null ? null : chainFrom(loads, register, index, 4);
                if (chain !== null && chain.base === result.argRegister &&
                    chain.offsets[0] === SCENE_OFFSET && chain.offsets[1] === CHAIN_MIDDLE_OFFSET) {
                    result.structOffset = chain.offsets[2];
                }
            }
        }

        // remote debug 字节：cmp ... , #1
        if (value === 1 && result.debugByteOffset === null) {
            const memory = memOf(instruction, 0) || memOf(instruction, 1);
            if (memory !== null && memory.size === 1) {
                const chain = chainFrom(loads.filter((load) => load.byte), memory.base, index, 1);
                if (chain !== null && chain.base === result.argRegister) {
                    result.debugByteOffset = Number(memory.disp);
                }
            }
        }
    }
    return result;
};

// SendToClientFilter 必须把 [retval+8] 与 #6 比较（hook.js 依赖这个形状）：
// 先 ldr/mov 读进一个寄存器，再 cmp 这个寄存器与 #6。
const validatesFilterShape = (instructions) => {
    const loadedFrom8 = new Set();
    for (const instruction of instructions) {
        const dest = regName(instruction, 0);
        const memory = memOf(instruction, 1);
        if (dest !== null && memory !== null && Number(memory.disp) === 8) {
            loadedFrom8.add(dest);
            continue;
        }
        if (instruction.mnemonic !== "cmp") continue;
        const register = regName(instruction, 0) || regName(instruction, 1);
        const value = immOf(instruction, 1) !== null ? immOf(instruction, 1) : immOf(instruction, 0);
        if (value === 6 && register !== null && loadedFrom8.has(register)) return true;
    }
    return false;
};

// ── 主流程 ──

const uniqueStart = (module, arch, values, name) => {
    if (values.size === 0) throw new Error(`${name}: no cross-reference found`);
    const starts = new Set();
    for (const address of values) {
        const start = functionStart(module, arch, address);
        if (start !== null) starts.add(start.toString());
    }
    if (starts.size !== 1) {
        throw new Error(`${name}: expected one owner function, found ${starts.size}`);
    }
    return ptr(Array.from(starts)[0]);
};

const detect = () => {
    if (Process.platform !== "darwin") {
        throw new Error("darwin autodetect requires macOS");
    }
    const arch = Process.arch;
    if (arch !== "arm64" && arch !== "x64") {
        throw new Error(`unsupported macOS architecture: ${arch}`);
    }
    const module = Process.findModuleByName(MODULE_NAME);
    if (module === null) {
        throw new Error(`${MODULE_NAME} is not loaded, open a miniapp first`);
    }

    const targets = {
        loadName: containingRanges(module, "[Perf] AppletIndexContainer::OnLoadStart"),
        startFailure: containingRanges(module, "create webview devtools failed."),
        filterName: containingRanges(module, "SendToClientFilter"),
        filterFile: containingRanges(module, "devtools_message_filter_applet_webview.cc"),
    };
    for (const name of Object.keys(targets)) {
        if (targets[name].length === 0) throw new Error(`anchor string missing: ${name}`);
    }

    const xrefs = arch === "arm64" ? arm64Xrefs(module, targets) : x64Xrefs(module, targets);

    const loadStart = uniqueStart(module, arch, xrefs.loadName, "AppletIndexContainer::OnLoadStart");
    const start = uniqueStart(module, arch, xrefs.startFailure, "DevToolsWebSocketServer::Start");

    const filterOwners = new Set();
    for (const address of xrefs.filterName) {
        const found = functionStart(module, arch, address);
        if (found !== null) filterOwners.add(found.toString());
    }
    const filterFileOwners = new Set();
    for (const address of xrefs.filterFile) {
        const found = functionStart(module, arch, address);
        if (found !== null) filterFileOwners.add(found.toString());
    }
    const shared = Array.from(filterOwners).filter((value) => filterFileOwners.has(value));
    if (shared.length !== 1) {
        throw new Error(`SendToClientFilter: expected one owner function, found ${shared.length}`);
    }
    const filter = ptr(shared[0]);

    if (!callsTarget(disassemble(loadStart, 0x1000), start)) {
        throw new Error("AppletIndexContainer::OnLoadStart does not call DevToolsWebSocketServer::Start");
    }

    const startInstructions = disassemble(start, 0x200);
    const layout = recoverLayout(startInstructions, arch);
    if (layout.structOffset === null) {
        throw new Error("cannot recover the remote-config pointer chain (StructOffset) in Start");
    }
    if (layout.structOffset <= 0 || layout.structOffset > 0x10000 || layout.structOffset % 8 !== 0) {
        throw new Error(`implausible StructOffset ${layout.structOffset}`);
    }

    if (!validatesFilterShape(disassemble(filter, 0x400))) {
        throw new Error("SendToClientFilter does not match the expected [value+8] == 6 shape");
    }

    const entry = {
        LoadStartHookOffset: toHex(offsetOf(module, loadStart)),
        LoadStartHookOffset2: toHex(offsetOf(module, start)),
        CDPFilterHookOffset: toHex(offsetOf(module, filter)),
        StructOffset: layout.structOffset,
    };
    if (layout.debugByteOffset !== null) {
        entry.RemoteDebugByteOffset = layout.debugByteOffset;
    }
    return { Version: 0, Arch: { [arch]: entry } };
};

// detect 是同步的，没有 Promise，直接 try/catch 回报结果。
// （win32.js 里 detect 是 async，所以那边用的是 .then。）
try {
    const config = detect();
    send({ type: RESULT_MESSAGE, config });
} catch (error) {
    send({ type: ERROR_MESSAGE, error: error && error.stack ? error.stack : String(error) });
}
