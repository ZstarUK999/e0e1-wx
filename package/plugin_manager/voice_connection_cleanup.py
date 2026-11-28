"""Complete the narrow Windows Proactor shutdown path that can raise WinError 10054.

Do not patch asyncio or filter connection errors generally. The protocol has already
received connection_lost when this *socket shutdown* fails; CPython's remaining
close/detach steps still need to run. Coroutine/network errors retain normal handling.
"""
from __future__ import annotations

import dis
import logging
import sys

LOG = logging.getLogger('plugin_manager')


def install_connection_cleanup(loop):
    if sys.platform != 'win32':
        return
    from asyncio.proactor_events import _ProactorBasePipeTransport
    callback = _ProactorBasePipeTransport._call_connection_lost
    code = callback.__code__
    shutdown_lines = {instruction.positions.lineno for instruction in dis.get_instructions(callback)
                      if instruction.opname in ('LOAD_METHOD', 'LOAD_ATTR') and instruction.argval == 'shutdown'}
    # qasync 0.28 overrides the setter/dispatcher but inherits a getter reading
    # BaseEventLoop's different field. Preserve its actual configured handler.
    previous = getattr(loop, '_QEventLoop__exception_handler', loop.get_exception_handler())
    if getattr(previous, '_voice_connection_cleanup', False) is True:
        return

    def handler(event_loop, context):
        error = context.get('exception')
        handle = context.get('handle')
        method = getattr(handle, '_callback', None)
        transport = getattr(method, '__self__', None)
        recognized = (isinstance(error, ConnectionResetError) and getattr(error, 'winerror', None) == 10054
                      and getattr(method, '__func__', None) is callback
                      and isinstance(transport, _ProactorBasePipeTransport)
                      and getattr(transport, '_closing', False))
        if recognized:
            traceback = error.__traceback__
            at_shutdown = False
            while traceback is not None:
                if traceback.tb_frame.f_code is code and traceback.tb_lineno in shutdown_lines:
                    at_shutdown = True
                    break
                traceback = traceback.tb_next
            sock = getattr(transport, '_sock', None)
            if at_shutdown and sock is not None:
                try:
                    sock.close()
                    transport._sock = None
                    server = getattr(transport, '_server', None)
                    if server is not None:
                        server._detach()
                        transport._server = None
                except Exception as cleanup_error:
                    context = dict(context, voice_cleanup_error=cleanup_error)
                else:
                    LOG.debug('语音连接关闭清理：对端已重置连接（Windows 10054），已关闭 socket 并释放传输资源')
                    return
        if previous is not None:
            previous(event_loop, context)
        else:
            event_loop.default_exception_handler(context)

    handler._voice_connection_cleanup = True
    loop.set_exception_handler(handler)
