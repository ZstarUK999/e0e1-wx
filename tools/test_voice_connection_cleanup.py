"""Exercise the real CPython callback; no external network or speech service."""
import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from package.plugin_manager.voice_connection_cleanup import install_connection_cleanup

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Windows Proactor callback workaround')


def reset_error(code=10054):
    error = ConnectionResetError('remote reset')
    error.winerror = code
    return error


def fixture(*, shutdown_error=None, protocol_error=None, close_error=None, previous=None):
    from asyncio.proactor_events import _ProactorBasePipeTransport
    loop = SimpleNamespace(handler=previous, forwarded=[])
    loop.get_exception_handler = lambda: loop.handler
    loop.set_exception_handler = lambda value: setattr(loop, 'handler', value)
    loop.default_exception_handler = lambda context: loop.forwarded.append(context)
    install_connection_cleanup(loop)
    transport = object.__new__(_ProactorBasePipeTransport)
    sock = Mock()
    sock.fileno.return_value = 123
    sock.shutdown.side_effect = shutdown_error
    sock.close.side_effect = close_error
    transport._sock = sock
    transport._closing = True
    transport._server = Mock()
    transport._protocol = Mock()
    transport._protocol.connection_lost.side_effect = protocol_error
    return loop, transport, sock


def invoke(loop, transport):
    callback = transport._call_connection_lost
    try:
        callback(None)
    except Exception as error:
        context = dict(exception=error, handle=SimpleNamespace(_callback=callback))
        loop.handler(loop, context)
        return context
    return None


def test_shutdown_reset_completes_socket_close_and_server_detach(caplog):
    loop, transport, sock = fixture(shutdown_error=reset_error())
    server = transport._server
    with caplog.at_level('DEBUG', logger='plugin_manager'):
        invoke(loop, transport)
    assert not loop.forwarded
    transport._protocol.connection_lost.assert_called_once_with(None)
    sock.close.assert_called_once()
    server._detach.assert_called_once()
    assert transport._sock is None and transport._server is None
    assert '10054' in caplog.text


def test_actual_protocol_reset_is_not_swallowed():
    loop, transport, sock = fixture(protocol_error=reset_error())
    context = invoke(loop, transport)
    assert loop.forwarded == [context]
    sock.close.assert_called_once()


def test_coroutine_reset_without_shutdown_handle_is_not_swallowed():
    loop, transport, sock = fixture()
    context = dict(exception=reset_error(), task=object())
    loop.handler(loop, context)
    assert loop.forwarded == [context]
    sock.close.assert_not_called()
    transport._sock = None


def test_other_socket_shutdown_error_is_not_swallowed():
    loop, transport, sock = fixture(shutdown_error=reset_error(10053))
    context = invoke(loop, transport)
    assert loop.forwarded == [context]
    sock.close.assert_not_called()
    transport._sock = None


def test_previous_handler_is_preserved_and_installation_is_idempotent():
    previous = Mock()
    loop, transport, sock = fixture(previous=previous)
    handler = loop.handler
    install_connection_cleanup(loop)
    assert loop.handler is handler
    context = dict(exception=ValueError('real failure'))
    loop.handler(loop, context)
    previous.assert_called_once_with(loop, context)
    transport._sock = None


def test_failed_cleanup_keeps_original_error_visible():
    loop, transport, sock = fixture(shutdown_error=reset_error(), close_error=OSError('close failed'))
    context = invoke(loop, transport)
    assert len(loop.forwarded) == 1
    assert loop.forwarded[0]['exception'] is context['exception']
    assert isinstance(loop.forwarded[0]['voice_cleanup_error'], OSError)
    transport._sock = None


def test_real_proactor_loop_reports_no_unhandled_callback_after_repair():
    async def scenario():
        loop = asyncio.get_running_loop()
        unexpected = []
        loop.set_exception_handler(lambda _, context: unexpected.append(context))
        install_connection_cleanup(loop)
        _, transport, sock = fixture(shutdown_error=reset_error())
        loop.call_soon(transport._call_connection_lost, None)
        await asyncio.sleep(.01)
        assert not unexpected
        assert transport._sock is None
        sock.close.assert_called_once()
    asyncio.run(scenario())


def test_qasync_preserves_its_actual_handler_and_handles_real_shutdown_callback():
    import os
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    from qasync import QEventLoop
    app = QApplication.instance() or QApplication([])
    loop = QEventLoop(app)
    previous = Mock()
    loop.set_exception_handler(previous)
    install_connection_cleanup(loop)
    installed = loop._QEventLoop__exception_handler
    install_connection_cleanup(loop)
    assert loop._QEventLoop__exception_handler is installed
    context = dict(exception=ValueError('preserve existing qasync error handling'))
    loop.call_exception_handler(context)
    previous.assert_called_once_with(loop, context)
    async def scenario():
        _, transport, sock = fixture(shutdown_error=reset_error())
        loop.call_soon(transport._call_connection_lost, None)
        await asyncio.sleep(.01)
        assert transport._sock is None
        sock.close.assert_called_once()
        assert previous.call_count == 1
    with loop:
        loop.run_until_complete(scenario())
