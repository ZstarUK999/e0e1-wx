import json
import logging
import time
from package.plugin_manager.douyin import DouyinCache,atomic_json

def test_connection_diagnostic_distinguishes_mismatch_and_stale_without_logging_token(tmp_path,caplog):
    cache=DouyinCache(tmp_path/'settings',tmp_path/'cache')
    cache.build='expected-build';cache.version='0.1.71'
    atomic_json(cache.mailbox('state'),{'token':'sensitive-secret','build':'actual-build','at':time.time()*1000})
    caplog.set_level(logging.INFO,logger='plugin_manager.douyin')
    cache.log_diagnostics();cache.log_diagnostics()
    assert len(caplog.records)==1
    assert 'token_mismatch' in caplog.text and 'sensitive-secret' not in caplog.text and cache.token not in caplog.text
    atomic_json(cache.mailbox('state'),{'token':cache.token,'build':'actual-build','at':time.time()*1000})
    cache.log_diagnostics();assert 'build_mismatch_need_reenter' in caplog.text
    atomic_json(cache.mailbox('state'),{'token':cache.token,'build':cache.build,'appid':'tt310e47b3ae06acc002','protocol':'static-v1','at':time.time()*1000-20000})
    cache.log_diagnostics();assert 'stale_heartbeat' in caplog.text


def test_connection_diagnostics_tolerates_corrupt_and_missing_state(tmp_path,caplog):
    cache=DouyinCache(tmp_path/'settings',tmp_path/'cache')
    caplog.set_level(logging.INFO,logger='plugin_manager.douyin')
    cache.log_diagnostics();assert 'FileNotFoundError' in caplog.text
    cache.mailbox('state').parent.mkdir(parents=True,exist_ok=True)
    cache.mailbox('state').write_text('{')
    cache.log_diagnostics();assert 'JSONDecodeError' in caplog.text
    cache.mailbox('state').write_text('{"at": "NaN"}')
    cache.log_diagnostics()


def network_state(cache,events,runtime='r1',**network):
    atomic_json(cache.mailbox('state'),{'token':cache.token,'build':cache.build,'runtime':runtime,'at':time.time()*1000,
        'keep_alive':{'active':True,'background':True},'network':{'state':'running','pushes':3,'events':events,**network}})


def test_network_events_are_logged_once_with_reason(tmp_path,caplog):
    cache=DouyinCache(tmp_path/'settings',tmp_path/'cache');cache.build='build'
    caplog.set_level(logging.INFO,logger='plugin_manager')
    cache.log_network();assert not caplog.records
    lost={'seq':2,'at':time.time()*1000,'type':'disconnected','link':'main','background':True,'frame_gap_ms':61000,
          'cause':'socket_close','code':1006,'reason':'server\nclosed'}
    network_state(cache,[{'seq':1,'at':time.time()*1000,'type':'background','background':True},lost])
    cache.log_network();cache.log_network()
    lines=[record for record in caplog.records if record.getMessage().startswith('抖音网络：连接断开')]
    assert len(lines)==1 and lines[0].levelno==logging.WARNING
    text=lines[0].getMessage()
    for part in ('主连接','后台','画面停止=61.0s','底层连接被关闭','代码=1006','说明=server closed'):assert part in text
    assert caplog.text.count('抖音后台网络：')==1 and cache.token not in caplog.text
    caplog.clear();network_state(cache,[{**lost,'seq':5,'cause':'heartbeat_timeout','code':None,'reason':''}])
    cache.log_network();assert '有 2 条较早的事件' in caplog.text and '超过心跳时限' in caplog.text and '代码=无' in caplog.text
    # A new game session starts its own numbering.
    caplog.clear();network_state(cache,[{**lost,'seq':1}],runtime='r2',push_error='boom')
    cache.log_network();cache.log_network()
    assert caplog.text.count('连接断开')==1 and caplog.text.count('抖音网络保护异常：boom')==1


def test_network_log_ignores_foreign_and_malformed_state(tmp_path,caplog):
    cache=DouyinCache(tmp_path/'settings',tmp_path/'cache');cache.build='build'
    caplog.set_level(logging.INFO,logger='plugin_manager')
    network_state(cache,[{'seq':1,'type':'closed'}]);cache.build='other';cache.log_network();assert not caplog.records
    cache.build='build'
    network_state(cache,['x',{'seq':'1'},{'seq':1,'type':'closed','at':'bad','code':'x','frame_gap_ms':None}]);cache.log_network()
    assert '连接已终止' in caplog.text
    atomic_json(cache.mailbox('state'),{'token':cache.token,'build':'build','network':[]});cache.log_network()


def test_background_clock_is_logged_once_and_missing_clock_warns(tmp_path,caplog):
    cache=DouyinCache(tmp_path/'settings',tmp_path/'cache');cache.build='build'
    caplog.set_level(logging.INFO,logger='plugin_manager')
    network_state(cache,[],clock='timer',clock_ticks=0,clock_error='');cache.log_network();assert '后台时钟' not in caplog.text
    network_state(cache,[],clock='worker',clock_ticks=4,clock_error='');cache.log_network();cache.log_network()
    assert caplog.text.count('抖音后台时钟：独立线程')==1
    caplog.clear();network_state(cache,[],runtime='r2',clock='timer',clock_ticks=0,clock_error='Worker 不可用');cache.log_network();cache.log_network()
    lines=[record for record in caplog.records if '后台时钟未启动' in record.getMessage()]
    assert len(lines)==1 and lines[0].levelno==logging.WARNING
    now=time.time()*1000
    network_state(cache,[{'seq':1,'at':now,'lost_at':now-700000,'type':'disconnected','cause':'socket_close','code':1006}],runtime='r2')
    cache.log_network();assert '实际关闭于700秒前' in caplog.text


def test_stalled_background_loop_warns_even_when_connected(tmp_path,caplog):
    cache=DouyinCache(tmp_path/'config',tmp_path/'cache');cache.build='build';caplog.set_level('INFO')
    def write(frames,**loop):
        network_state(cache,[],frames_stopped=True)
        value=json.loads(cache.mailbox('state').read_text(encoding='utf-8'))
        atomic_json(cache.mailbox('state'),{**value,'loop':{'native_frames':5,'driven_frames':frames,**loop}})
        cache._next_network_summary=0.0;cache.log_network()
    write(10);write(1200);assert '主循环没有推进' not in caplog.text
    write(1200);assert '主循环没有推进' in caplog.text
    caplog.clear();write(2400,error='boom');write(3600,error='boom')
    assert caplog.text.count('主循环异常：boom')==1 and '主循环没有推进' not in caplog.text
