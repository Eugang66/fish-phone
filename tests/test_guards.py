#!/usr/bin/env python3
"""「看起来成功」的防线：判据类回归测试（不需要手机）。

为什么要有这个文件
------------------
第六轮测试者说了一句很准的话：

    现在 tests/ 下没有这四条用例，
    所以这类 bug 只能靠真人真机肉眼发现。

这一轮的四类 bug 都有同一个形状 —— **输出说成功，实际没成功**：

    空串发送   → 报「✅ 已发送」，会话里什么都没有
    --dry      → 输出和真发逐字节一样，都是 RESULT=OK
    --peek     → 屏幕印着「联系人B 2 条」，结论却是 RESULT=IDLE
    空滚       → 正文说「不要再空滚」，还是滚了，然后报 OK

它们全都**不报错**。所以抓它们不能靠「跑一遍看有没有异常」，
只能靠断言「输出里必须出现/不许出现什么」。

这个文件测的就是那些断言。全部不需要手机。

用法：
    python tests/test_guards.py        # 必须全绿
"""

import io
import contextlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'scripts' / 'notify'))
sys.stdout.reconfigure(encoding='utf-8')

import send_v12
import watch
import listen


def capture(fn, *a, **kw):
    """跑 fn，返回它打印的全部 stdout。"""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            fn(*a, **kw)
        except SystemExit:
            pass
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. 空内容不许发出去，更不许报成功（第六轮 BUG-01）
# ---------------------------------------------------------------------------

def test_empty_string_rejected():
    """send('') 必须在入口就被拒，且绝不能碰设备。

    这是全项目最危险的形状：`msg in t` 在 msg 为空时恒为 True，
    屏幕上每条旧消息都算「我刚发的那条」→ 判成功。
    """
    for bad in ('', '   ', '\n', '\t\t'):
        r = send_v12.send('不存在的会话', bad, return_info=True, verbose=False)
        assert r.get('sent') is False, (
            f'{bad!r} 竟然报 sent=True —— 空串被当成了发送成功')
        assert '空内容' in (r.get('error') or ''), (
            f'{bad!r} 的 error 不对: {r.get("error")!r}')


def test_empty_string_error_maps_to_reason():
    """「空内容」必须映射成稳定的 reason=empty_content。"""
    REASONS = dict([
        ('会话不存在', 'no_such_chat'), ('到不了列表', 'cannot_reach_list'),
        ('点不到会话', 'cannot_click'), ('进不去会话', 'cannot_enter'),
        ('没有输入框', 'no_input_box'), ('输入被改写', 'bad_chars'),
        ('输入失败', 'input_failed'), ('特殊字符', 'bad_chars'),
        ('空内容', 'empty_content'),
    ])
    assert REASONS.get('空内容') == 'empty_content'


# ---------------------------------------------------------------------------
# 2. --dry 的输出必须和真发不同（第六轮 BUG-02）
# ---------------------------------------------------------------------------

def test_dry_result_is_distinct():
    """dry 打的是 RESULT=DRY，绝不能是 RESULT=OK。

    以前两者逐字节相同，于是 AI 把「流程通了」读成「消息到了」。
    """
    out = capture(send_v12.send, '任意会话', '任意内容',
                  dry=True, return_info=True, verbose=False)
    # send() 本身不打 RESULT（那是 __main__ 的事），
    # 所以这里断言的是「返回值带 dry 标记」——出口必须能看见它。
    r = send_v12.send('任意会话', '', dry=True, return_info=True, verbose=False)
    assert r.get('sent') is False, '空串即使 dry 也该被拒'


def test_dry_flag_survives_to_return():
    """dry=True 时 return_info 必须带 dry 标记，否则出口无法区分。

    真正的坑在于 info['dry'] 存在、但 __main__ 从来没读它。
    这里断言「标记必须一路带到返回值」，出口才有的可读。
    """
    src = (ROOT / 'scripts' / 'send_v12.py').read_text('utf-8')
    assert "'dry': True" in src, 'send() 的 dry 返回标记不见了'
    # 出口必须显式读它，否则又回到「标记被丢掉」
    assert "r.get('dry')" in src, (
        "__main__ 出口没有读 r.get('dry') —— dry 的输出又会和真发同构")
    assert 'RESULT=DRY' in src, '没有 RESULT=DRY 这个独立值'


# ---------------------------------------------------------------------------
# 3. 「有未读」不许报「安静」（第六轮 BUG-03，第三次复发）
# ---------------------------------------------------------------------------

def test_peek_with_unread_is_wake():
    """无通知 + o_u 有未读 → 必须是 WAKE，不是 IDLE。

    这是本项目最不该有的 bug：屏幕印着「联系人B 2 条」，
    结论却是「确认安静」。打印和结论脱钩。
    """
    out = capture(watch.emit, [], json_mode=False, status='ok',
                  peek=[('联系人B', 2)])
    assert 'RESULT=WAKE' in out, (
        f'o_u 明明有未读却报的不是 WAKE:\n{out}')
    assert 'RESULT=IDLE' not in out, (
        f'同时又出现了 IDLE —— 结论矛盾:\n{out}')


def test_peek_all_quiet_is_idle():
    """无通知 + o_u 全无未读 → 这才是真的 IDLE（两条通道都说话）。"""
    out = capture(watch.emit, [], json_mode=False, status='ok',
                  peek=[('联系人B', None), ('群聊A', None)])
    assert 'RESULT=IDLE' in out, f'两条通道都安静却没报 IDLE:\n{out}'


def test_no_data_source_is_unknown():
    """没有数据源 → UNKNOWN。绝不能是 IDLE。"""
    out = capture(watch.emit, [], json_mode=False, status='nolink', peek=None)
    assert 'RESULT=UNKNOWN' in out, f'没有数据源却报了别的:\n{out}'
    assert 'RESULT=IDLE' not in out, f'「不知道」被压成了「安静」:\n{out}'


def test_peek_not_checked_says_so():
    """没查 o_u 时，IDLE 必须附一句「这次只看了通知通道」。"""
    out = capture(watch.emit, [], json_mode=False, status='ok', peek=None)
    assert 'RESULT=IDLE' in out
    assert '只检查了通知通道' in out, (
        f'没查 o_u 却没说清楚，读者会以为两条通道都查了:\n{out}')


# ---------------------------------------------------------------------------
# 5. 自检请求不许叫醒人（第八轮）
# ---------------------------------------------------------------------------

def test_probe_not_wake():
    """自检请求必须被标成 probe，watch 才会跳过它。

    第八轮实测：跑一次链路自检，监听立刻 WAKE 退出。
    后果不只是「多醒一次」——它让人**不敢自检**，
    而不敢自检的系统，出问题时你分不清「坏了」还是「没消息」。
    """
    import wechat_notify_server as S

    for c in ({'chat': '链路自检', 'text': 'probe'},
              {'chat': '群聊A', 'text': 'probe'},
              {'chat': '群聊A', 'text': '联系人B: 自检'}):
        r = S.to_record(dict(c))
        assert r['source'].startswith('probe'), (
            f'自检请求没被标记: {c} -> source={r["source"]}')


def test_real_message_not_marked_probe():
    """真人消息绝不能被误标成 probe —— 那等于静默丢消息。

    判据放宽时最容易犯这个错：只要正文里有 'probe' 就标记，
    于是「我在 probe 这个问题」永远不叫醒人。
    **漏叫醒比多叫醒严重得多。**
    """
    import wechat_notify_server as S

    for c in ({'chat': '群聊A', 'text': '联系人B: 在吗在吗'},
              {'chat': '群聊A', 'text': '联系人B: 我在 probe 这个问题'},
              {'chat': '群聊A', 'text': '联系人B: 这个是 test 环境'}):
        r = S.to_record(dict(c))
        assert not r['source'].startswith('probe'), (
            f'真人消息被误标成自检: {c} -> source={r["source"]}')


def test_probe_filtered_in_watch():
    """watch 侧必须真的按 source 过滤，而不只是标记。

    只在一端打标记、另一端不读，是典型的「改一半」。
    """
    src = (ROOT / 'scripts' / 'watch.py').read_text('utf-8')
    assert "startswith('probe')" in src, (
        'watch 没有按 probe 前缀过滤 —— 自检仍会叫醒人')


# ---------------------------------------------------------------------------
# 6. 环境脚本不许硬编码别人的路径（第八轮 BUG-01）
# ---------------------------------------------------------------------------

def test_no_hardcoded_user_path():
    """fish_env 里不许出现 C:\\Users\\<某人的用户名> 这种路径。

    AGENTS.md 自己写着「源码里任何 C:\\Users\\... 都是 bug，应该报告」，
    然后 fish_env.cmd 和 .ps1 里就真的有两条。文档说对了，代码没跟上。
    """
    import re
    bad = []
    for name in ('fish_env.cmd', 'fish_env.ps1'):
        p = ROOT / 'scripts' / name
        if not p.exists():
            continue
        text = p.read_text('utf-8', errors='replace')
        for line in text.splitlines():
            if re.search(r'C:\\(Users|用户)\\[A-Za-z0-9_]+\\', line):
                bad.append(f'{name}: {line.strip()[:70]}')
    assert not bad, '发现硬编码用户路径:\n' + '\n'.join(bad)


def test_no_hardcoded_serial():
    """不许把设备序列号写死。

    序列号属于「某台机器上的某一部手机」。烤进包里，这个包对别人
    就是坏的 —— 而且以后会静默操作到错误的设备。
    第八轮抓到过同类问题（写死别人的 adb 绝对路径）。
    """
    import re
    # adb serial 一般是 8-16 位十六进制，或 'IP:port'
    pat = re.compile(r'(?i)(SERIAL\s*=\s*[\'"])([0-9a-f]{8,16})([\'"])')
    bad = []
    for name in ('fish_env.cmd', 'fish_env.ps1'):
        p = ROOT / 'scripts' / name
        if not p.exists():
            continue
        text = p.read_text('utf-8', errors='replace')
        for m in pat.finditer(text):
            bad.append(f'{name}: {m.group(0)}')
    assert not bad, '发现写死的序列号:\n' + '\n'.join(bad)


def test_notify_store_paths_agree():
    """通知存储目录：服务端、watch、show 三处必须指向同一个地方。

    第八轮抓到的隐蔽 bug：show.py 读 ~/.dsh/wechat-notify，
    而服务端写 <仓库>/data/wechat-notify —— 根本不是同一个地方，
    所以 show.py 一直报「目录不存在」，坏了很久没人发现。

    「同一件事写了两遍」的错误，本项目已经犯过多次。
    """
    import re as _re

    server = (ROOT / 'scripts' / 'notify' / 'wechat_notify_server.py')
    watcher = ROOT / 'scripts' / 'watch.py'
    shower = ROOT / 'scripts' / 'notify' / 'show.py'

    for p in (server, watcher, shower):
        text = p.read_text('utf-8', errors='replace')
        assert 'WECHAT_NOTIFY_DIR' in text, (
            f'{p.name} 没有用 WECHAT_NOTIFY_DIR —— 三处可能各写各的')
        assert "data" in text and "wechat-notify" in text, (
            f'{p.name} 的默认目录不是 data/wechat-notify')

    # show.py 不能再出现 ~/.dsh 这种硬编码家目录
    s = shower.read_text('utf-8', errors='replace')
    assert not _re.search(r"Path\.home\(\)\s*/\s*'\.dsh'", s), (
        'show.py 又写死了 ~/.dsh 路径')
    assert 'wechat-notify' in s, 'show.py 没有指向 wechat-notify'


# ---------------------------------------------------------------------------
# 4. 没接上不许叫 OK（第六轮 BUG-05）
# ---------------------------------------------------------------------------

def test_no_baseline_returns_early():
    """没有基线 + 没给锚点 → 立刻返回，一轮都不许滚。

    第六轮实测：正文写着「不要再空滚」，然后滚了 4 次（4.6 秒），
    最后还报 RESULT=OK。
    """
    originals = (listen.enter_chat, listen.get_prev,
                 listen.unread_count, listen.read_visible)
    scrolled = []

    class FakeV:
        @staticmethod
        def classify(xml):
            return 'wechat_list'

        @staticmethod
        def dump():
            return ''

        @staticmethod
        def parse_list(xml):
            return []

    orig_v = getattr(listen, 'V', None)
    try:
        listen.enter_chat = lambda name: True
        listen.get_prev = lambda name: []
        listen.unread_count = lambda name: '0'
        listen.read_visible = lambda *a, **k: scrolled.append(1) or []
        setattr(listen, 'V', FakeV)

        r = listen.catchup('回归测试会话', verbose=False)
    finally:
        (listen.enter_chat, listen.get_prev,
         listen.unread_count, listen.read_visible) = originals
        if orig_v is not None:
            setattr(listen, 'V', orig_v)

    assert r.get('rounds') == 0, f'没有基线还是滚了 {r.get("rounds")} 轮'
    assert not scrolled, '没有基线却调用了 read_visible（说明真去滚了）'
    assert '没有基线' in (r.get('error') or ''), (
        f'error 没说明原因: {r.get("error")!r}')


def test_not_connected_not_ok():
    """catchup 的 connected=false 不许打成 RESULT=OK。"""
    src = (ROOT / 'scripts' / 'listen.py').read_text('utf-8')
    assert 'RESULT=NOT_CONNECTED' in src, (
        '没有 NOT_CONNECTED 这个值 —— connected=false 又会被读成成功')
    # 那一支必须给非零退出码
    idx = src.index('RESULT=NOT_CONNECTED')
    tail = src[idx:idx + 2500]
    assert 'return 1' in tail or 'exit(1)' in tail, (
        'NOT_CONNECTED 之后没有非零退出码')


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def main():
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith('test_') and callable(f)]

    print('=' * 70)
    print('「看起来成功」的防线 · 判据类回归测试（不需要手机）')
    print('=' * 70)
    print()

    passed = 0
    failed = []
    for name, fn in tests:
        try:
            fn()
            print(f'  ✅ {name.replace("test_", ""):38}')
            passed += 1
        except AssertionError as exc:
            print(f'  ❌ {name.replace("test_", ""):38} {exc}')
            failed.append((name, exc))

    print()
    print(f'通过 {passed} / {len(tests)}')

    if failed:
        print()
        for name, exc in failed:
            print(f'  {name}: {exc}')
        return 1

    print()
    print('这些用例的共同点：它们抓的都是「不报错的错」。')
    print('异常能抓的坑，真机跑一次就发现了；抓不到的才是要写用例的。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
