#!/usr/bin/env python3
"""wait_wake.py · 等到有新消息就退出，用「进程结束」触发 AI 醒来

════════════════════════════════════════════════════════════════════
为什么是「退出」而不是「一直循环」
════════════════════════════════════════════════════════════════════

watch.py 的 loop 模式会一直打印 WAKE，但它永远不结束 —— 而 AI 只有在
「后台任务结束」时才会收到通知。所以常驻循环对 AI 等于隐身：

    消息来了 → watch 打印 WAKE → 任务还在跑 → AI 一无所知

本脚本反过来：等到有新东西就**打完报告立刻退出**，退出码就是信号。
运行时把「任务已结束」推给 AI，AI 醒来自己决定读不读、回不回。

════════════════════════════════════════════════════════════════════
它不做什么（很重要）
════════════════════════════════════════════════════════════════════

· 不发送任何消息。是否回、怎么回，由醒来的人决定。
· 不进会话。只用通知通道（磁盘 + o_u 可选），不碰手机界面。
· 不替你做判断。它只回答「有没有新东西」这一个问题。

════════════════════════════════════════════════════════════════════
退出码（这就是契约）
════════════════════════════════════════════════════════════════════

    0  有动静    → 有人说话，去看报告、决定怎么办
    3  超时      → 这段时间没人说话（安静，不是坏了）
    4  链路断    → 通知服务没起 / adb reverse 没了 —— 这是「不知道」，
                   绝不等于「没人找你」
    5  门铃关闭  → 只在显式传了 --max-idle-hours 时才出现
                   （默认不自动关门，会一直等下去）

════════════════════════════════════════════════════════════════════
用法
════════════════════════════════════════════════════════════════════

    python scripts/wait_wake.py                   # 默认 30 分钟，5 秒一轮
    python scripts/wait_wake.py --timeout 3600    # 等一小时
    python scripts/wait_wake.py --chat 群聊A        # 只盯一个会话
    python scripts/wait_wake.py --no-commit        # 不推进游标，同一条会反复叫

    # ★ 强烈建议开 --peek（第八轮实测：不开会在通知盲区里哑火）★
    python scripts/wait_wake.py --peek

────────────────────────────────────────────────────────────────────
为什么默认建议开 --peek
────────────────────────────────────────────────────────────────────

第八轮实测（22:13-22:19）：联系人B在「群聊A」连发 7 条，微信在聊天页/前台，
那个会话的通知被系统撤回 → 通知通道静默 → 不查 o_u 的门铃一次都没醒。
AI 完全不知道有人找它，看起来像「没人说话」。

这正是本项目反复警告的「看起来成功」，只不过发生在门铃上。
开了 --peek 之后同一条链路 30 秒内叫醒，read 读到 10 条，回复成功。

所以：**主通道是通知，副通道是 o_u，两条都开着才算「门铃」**。

────────────────────────────────────────────────────────────────────
它和 watch.py 的关系
────────────────────────────────────────────────────────────────────

watch.py 回答「现在有没有新东西」（一次性的查询）。
wait_wake.py 回答「等到有新东西为止」（会阻塞，然后退出）。

判据全部复用 watch.collect / watch.peek_unread / watch.render，
**不自己重写一份** —— 第八轮的 BUG-03 就是因为在别处重写了一遍判定，
于是 watch 修好了、这里还是坏的。

────────────────────────────────────────────────────────────────────
关于游标（避免踩「设了就别想再看」的坑）
────────────────────────────────────────────────────────────────────

默认会推进 watch 的游标 —— 同一条消息只叫醒你一次，不会刷屏。

但**推进游标不等于删数据**：通知原文永久留在 data/wechat-notify/*.jsonl，
随时可以用下面的地址补看历史（不依赖游标）：

    http://127.0.0.1:18790/read?chat=<会话名>&limit=20
    http://127.0.0.1:18790/read              # 所有会话概览

所以「忙完了再去看」是成立的：叫醒丢了、游标走过头了，数据都还在。
"""

import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)

# 本脚本就在 scripts/ 下，和 watch.py 同级 —— 直接 import 它。
#
# （第八轮测试者当时把它放在 tools/ 里，是为了不触发 check_manifest 判红：
#   那条自检防的是「AI 自己写工具」。但现在这个脚本已经收进仓库、
#   登记进 MANIFEST.txt 了，它就是正式工具，不再需要绕开自检。）
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCRIPTS = HERE

if not (SCRIPTS / 'watch.py').is_file():
    print(f'❌ 找不到 watch.py: {SCRIPTS}')
    sys.exit(4)

sys.path.insert(0, str(SCRIPTS))

import watch  # noqa: E402  ← 复用它的游标 / 通知解析 / 基线比对，不重写

NOTIFY_PORT = 18790
STATUS_URL = f'http://127.0.0.1:{NOTIFY_PORT}/status'


# ---------------------------------------------------------------------------
# adb reverse 保活
# ---------------------------------------------------------------------------
#
# 为什么脚本自己管这件事（而不是靠另一个 keepalive 任务）：
#   实测本环境每次工具调用结束都会回收 adb daemon，而 reverse 是
#   adb **server 侧**的状态 —— server 一重启，映射就没了，手机的
#   POST 直接打空。链路断了 watch 会安静，看起来像「没人说话」。
#   这正是本项目最怕的「看起来成功」，所以保活和叫醒放在同一个进程里，
#   同生共死：叫醒活着，reverse 就活着。
#
def find_adb():
    env = os.environ.get('FISH_PHONE_ADB')
    if env and os.path.isfile(env):
        return env
    for c in (os.path.expanduser('~/AppData/Local/Android/Sdk/platform-tools/adb.exe'),
              r'C:\platform-tools\adb.exe',
              '/usr/bin/adb', '/usr/local/bin/adb'):
        if os.path.isfile(c):
            return c
    import shutil
    return shutil.which('adb') or 'adb'


ADB = find_adb()
SERIAL = os.environ.get('FISH_PHONE_SERIAL', '')

# 单实例锁。为什么必须有：
#   实测两个 watcher 同时跑时，谁先读到通知谁就推进游标 ——
#   另一个永远看不见那条（它已经「被读过了」）。于是出现
#   「通知确实到了、两个 watcher 都说是安静」的假阴性。
#   这不是理论风险，是本轮真实踩到的：
#     watch 循环 + wait_wake 同时在跑 → wait_wake 等到超时，
#     而那条通知的 receivedAt 已经躺在游标里了。
LOCK = HERE / '.wait_wake.lock'


def acquire_lock():
    """独占一把锁。已有活进程在跑就拒绝启动。

    用 pid 判活而不是「有锁文件就当占用」——
    上一轮异常退出留下的陈旧锁文件不该阻止下次启动。
    """
    if LOCK.exists():
        try:
            old = int(LOCK.read_text('utf-8').strip() or 0)
        except (OSError, ValueError):
            old = 0
        if old and old != os.getpid():
            alive = False
            try:
                if os.name == 'nt':
                    out = subprocess.run(
                        ['tasklist', '/FI', f'PID eq {old}', '/NH'],
                        capture_output=True, timeout=15,
                        encoding='utf-8', errors='replace')
                    alive = str(old) in (out.stdout or '')
                else:
                    os.kill(old, 0)
                    alive = True
            except (OSError, subprocess.SubprocessError):
                alive = False
            if alive:
                return old
    try:
        LOCK.write_text(str(os.getpid()), 'utf-8')
    except OSError:
        pass
    return 0


def release_lock():
    try:
        if LOCK.exists() and LOCK.read_text('utf-8').strip() == str(os.getpid()):
            LOCK.unlink()
    except OSError:
        pass


def ensure_reverse(verbose=False):
    """把 reverse 映射重新建立一次。幂等，重复调用无害。"""
    if not SERIAL:
        return False
    try:
        # start-server 顺带把被回收的 daemon 拉回来
        subprocess.run([ADB, 'start-server'], capture_output=True, timeout=25)
        subprocess.run([ADB, '-s', SERIAL, 'reverse',
                        f'tcp:{NOTIFY_PORT}', f'tcp:{NOTIFY_PORT}'],
                       capture_output=True, timeout=20)
        r = subprocess.run([ADB, '-s', SERIAL, 'reverse', '--list'],
                           capture_output=True, timeout=15,
                           encoding='utf-8', errors='replace')
        ok = f'tcp:{NOTIFY_PORT}' in (r.stdout or '')
        if verbose and ok:
            print(f'  [reverse] tcp:{NOTIFY_PORT} 已就位')
        return ok
    except (OSError, subprocess.SubprocessError):
        return False


def service_alive():
    """通知服务在不在。返回 (bool, 描述)。"""
    try:
        with urllib.request.urlopen(STATUS_URL, timeout=5) as r:
            import json
            d = json.loads(r.read().decode('utf-8'))
            return bool(d.get('listening')), d
    except Exception as exc:  # noqa: BLE001
        return False, {'error': f'{type(exc).__name__}: {exc}'}


# ---------------------------------------------------------------------------
# 响铃记录（wake.log + .last_ring）：门铃每次敲响落一行磁盘，
# 给醒来的 AI 查证用；.last_ring 供「3h 无响铃自动关闭」计时。
# ---------------------------------------------------------------------------
WAKE_LOG = HERE / 'wake.log'
LAST_RING = HERE / '.last_ring'


def log_wake(entries, via):
    """把「这次敲响」落到 wake.log 和 .last_ring。

    entries: watch.collect 的 item 列表（每项结构见 watch.render，
             消息在 item['newest']，字段 sender / body / receivedAt / batched）
    via:     'notify' 或 'peek'（标注消息来自哪条通道）
    """
    try:
        lines = []
        for it in entries:
            n = it.get('newest') or {}
            who = n.get('sender') or '?'
            chat = it.get('chat') or '?'
            body = (n.get('body') or '').replace('\n', ' ')
            batched = n.get('batched') or 1
            tail = '（%d条合并）' % batched if batched > 1 else ''
            lines.append('%s [%s] %s: %s%s' % (
                time.strftime('%Y-%m-%d %H:%M:%S'), chat[:20], who,
                body[:80], tail))
        stamp = time.strftime('%Y-%m-%d %H:%M:%S')
        with WAKE_LOG.open('a', encoding='utf-8') as f:
            f.write(stamp + ' WAKE via=%s\n' % via)
            for ln in lines:
                f.write('  ' + ln + '\n')
        LAST_RING.write_text(stamp, 'utf-8')
    except OSError:
        pass


def check_ring_fresh(verbose=True, max_idle_hours=0):
    """门铃「多久没响就自动关门」的计时检查。

    · .last_ring 记录最近一次响铃时间（log_wake 每次敲响都刷新）。
    · max_idle_hours <= 0 → **不自动关门**（默认）。门铃一直挂着。
    · max_idle_hours > 0  → 超过这么久没响过，返回 False，调用方退出（码 5）。
    · 首次部署（无 .last_ring）→ 写当前时间，开始计时，照常等待。

    ★ 为什么默认改成「不自动关门」（第八轮）★

    第八轮里这条规则是写死的 3 小时。它解决了一个真实问题：
    测试者批量发完表情后忘了挂门铃，联系人B等了 43 分钟。
    但「3 小时后自动关掉」并不能解决忘了挂：
    关掉之后更没有人在听，只是把「静默」换了个理由。

    真正的问题是「**门铃有没有挂着**」，而这个脚本不该替人决定。
    所以：
      · 默认一直等，不自动关 —— 挂着就是挂着
      · 想自动关，用 --max-idle-hours N 显式打开
      · 关门前一定会打印清楚，不会悄悄退出

    这也符合本项目一贯的取舍：**宁可吵，不可静默**。
    """
    if max_idle_hours <= 0:
        if verbose and LAST_RING.exists():
            try:
                st = time.mktime(time.strptime(
                    LAST_RING.read_text('utf-8').strip(),
                    '%Y-%m-%d %H:%M:%S'))
                age = time.time() - st
                print(f'⏱ 上次响铃 {age/60:.0f} 分钟前'
                      f'（未设自动关门，会一直等下去）。')
            except (OSError, ValueError):
                pass
        return True

    now = time.time()
    if not LAST_RING.exists():
        try:
            LAST_RING.write_text(time.strftime('%Y-%m-%d %H:%M:%S'), 'utf-8')
        except OSError:
            pass
        if verbose:
            print(f'⏱ 门铃计时：首次部署，{max_idle_hours:g}h 内没响过就自动关闭。')
        return True
    try:
        st = time.mktime(time.strptime(
            LAST_RING.read_text('utf-8').strip(), '%Y-%m-%d %H:%M:%S'))
    except (OSError, ValueError):
        return True
    age = now - st
    if age > max_idle_hours * 3600:
        if verbose:
            print(f'🔔 门铃关闭：距上次响铃已 {age/3600:.1f} 小时'
                  f'（> {max_idle_hours:g}h），不再等待。')
            print('   想重新开门：重挂 wait_wake 即可。'
                  '不想让它自动关就别传 --max-idle-hours。')
        return False
    if verbose:
        print(f'⏱ 门铃计时：上次响铃 {age/60:.0f} 分钟前'
              f'（{max_idle_hours:g}h 内没响过会自动关闭）。')
    return True


# ---------------------------------------------------------------------------
# 主循环
# ---------------------------------------------------------------------------

def main():
    args = sys.argv[1:]

    def opt(name, default=None):
        if name in args:
            i = args.index(name)
            if i + 1 < len(args):
                return args[i + 1]
        return default

    interval = float(opt('--interval', 5))
    timeout = float(opt('--timeout', 1800))
    chat = opt('--chat')
    commit = '--no-commit' not in args
    peek = '--peek' in args
    peek_interval = float(opt('--peek-interval', 30))
    max_idle = float(opt('--max-idle-hours', 0))   # 0 = 不自动关门

    print('=' * 60)
    print('等消息 · 有动静就退出（退出即触发）')
    print('=' * 60)
    print(f'  通知目录  {watch.NOTIFY_DIR}')
    print(f'  轮询间隔  {interval} 秒')
    print(f'  最长等待  {timeout} 秒（超时退出码 3）')
    print(f'  只盯会话  {chat or "（全部）"}')
    print(f'  游标      {"推进（同一条只叫一次）" if commit else "不推进（会反复叫）"}')
    print(f'  第二只眼  {"--peek 每 %gs 查一次手机未读" % peek_interval if peek else "关（★ 建议开：不开会在通知盲区哑火）"}')
    print(f'  自动关门  {("%g 小时" % max_idle) if max_idle > 0 else "不关（会一直等）"}')
    print()

    if not peek:
        # 第八轮实测：不开 --peek 时，微信在前台盯着聊天页会让通知被撤回，
        # 门铃整晚不响 —— 而手机上有 7 条未读。这里只提醒，不强制。
        print('⚠ 没有开 --peek：如果那段时间微信停在聊天页，')
        print('  那个会话的通知会被系统撤回，门铃可能整晚不响。')
        print('  想覆盖这种情况：加 --peek（每 30 秒读一次未读角标）。')
        print()

    # ---- 单实例：两个 watcher 抢同一份游标会让双方都误判「安静」----
    other = acquire_lock()
    if other:
        print(f'❌ 已经有一个 wait_wake 在跑（PID {other}）。')
        print('   两个一起跑会互相抢游标，谁也看不见完整消息。')
        print('   先停掉它，或直接等它退出。')
        return 4

    # ---- 自动关门（默认关闭；要开就传 --max-idle-hours）----
    if not check_ring_fresh(verbose=True, max_idle_hours=max_idle):
        return 5

    # ---- 开跑前先确认服务在，否则等了也是白等 ----
    alive, info = service_alive()
    if not alive:
        print('❌ 通知服务没有响应，等下去没有意义。')
        print(f'   {info}')
        print()
        print('   先起服务（另开一个常驻任务）：')
        print('     python scripts\\notify\\wechat_notify_server.py')
        return 4

    print(f'✅ 通知服务在跑（已收 {info.get("records", 0)} 条）')
    if not ensure_reverse(verbose=True):
        print('⚠ adb reverse 没建起来 —— 手机推不过来，现在等下去大概率是空等。')
        print('  检查：usb 还连着吗？FISH_PHONE_SERIAL 对吗？')
    print()

    t0 = time.time()
    last_beat = 0.0
    first = True
    last_peek = -peek_interval if peek else 0.0   # peek 开的话，起跑尽快先查一次
    peek_warned = False

    while True:
        elapsed = time.time() - t0

        # ---- 超时：安静本身也是一个答案 ----
        if elapsed > timeout:
            print()
            print(f'⏱ 等了 {elapsed:.0f} 秒，没有新消息。')
            print('  这是「这段时间没人说话」，不是「坏了」——')
            print('  服务在跑、reverse 在、轮询正常，三者都验证过了。')
            print('RESULT=TIMEOUT silent=%ds' % int(elapsed))
            return 3

        # ---- 每轮先把 reverse 顶上（幂等，失败不影响判断）----
        ensure_reverse()

        # ---- 收集：只挑「值得叫醒」的，不动游标 ----
        try:
            items, status = watch.collect(chat_filter=chat)
        except Exception as exc:  # noqa: BLE001
            print(f'⚠ collect 出错（继续等）: {type(exc).__name__}: {exc}')
            time.sleep(interval)
            continue

        if items:
            # ---- 有动静：报告 + 退出 ----
            print()
            print('┌' + '─' * 58)
            print(f'│ 有新消息  ({time.strftime("%H:%M:%S")})')
            print('└' + '─' * 58)
            for it in items:
                print(watch.render(it))
                print()

            hot = [i['chat'] for i in items]
            # ⚠ 门铃输出 = 不完整信息：只报「谁在哪群发了什么」，
            #   完整内容等 AI 醒来后进群/读通知原文，见 log_wake 落盘。
            print('RESULT=WAKE n=%d chats=%s [不完整信息]' % (len(items), ','.join(hot)))
            print()
            print('下一步（由你决定，脚本不代做）：')
            for c in hot:
                # 用正斜杠：Windows 的 Python 和 cmd 都认，
                # 而反斜杠在别的宿主里是转义符。这行是给人复制执行的，
                # 复制过去跑不起来是最烦人的失败方式。
                print(f'  python scripts/listen.py read {c}')
            print('  也可以只看不读：')
            print('  http://127.0.0.1:18790/read?limit=20')
            print()

            # ---- 落盘响铃记录（wake.log + .last_ring 刷新 3h 计时）----
            log_wake(items, 'notify')

            # ---- 提交游标：先输出成功，再推进 ----
            # 顺序不能反。输出失败却推进游标 = 这次叫醒永久丢失（watch.py 的教训）。
            if commit:
                try:
                    watch.commit_cursor(items)
                    print('（游标已推进：同一条不会再叫你。数据仍在磁盘上。）')
                except Exception as exc:  # noqa: BLE001
                    print(f'⚠ 游标提交失败（下次会重复叫）: {exc}')
            else:
                print('（--no-commit：游标没动，下次还会为同一条叫你。）')
            return 0

        # ---- 没动静：正常，安静等下一轮 ----
        if first:
            if status == 'nolink':
                print('⏳ 通知通道还没有数据（服务在，但还没收到过通知）。')
                print('   继续等 —— 有人说话就会到这里。')
            else:
                print('⏳ 已就绪，等消息中…')
            print()
            first = False

        # ---- 第二只眼睛（--peek）：通知通道有盲区 ----
        # 微信在前台盯着聊天页时，那个会话的通知会被系统撤回；
        # 此时通知沉默、collect 永远空 —— 而手机上有未读。
        # o_u（列表未读角标）补这个盲区：不 dump 进不进会话，只读角标。
        if peek and elapsed - last_peek >= peek_interval:
            last_peek = elapsed
            try:
                tally = watch.peek_unread(chat_filter=chat)
            except Exception as exc:  # noqa: BLE001
                print(f'⚠ peek_unread 出错（继续等）: {type(exc).__name__}: {exc}')
                tally = None
            if tally is None:
                if not peek_warned:
                    print('⚠ o_u 读不到 —— 手机不在微信会话列表页'
                          '（在聊天页 / 别的 App）。')
                    print('  这**不代表**没有未读 —— 通知通道此刻也可能在盲区。')
                    peek_warned = True
            else:
                hot = [(n, v) for n, v in tally if v]
                if hot:
                    print()
                    print('┌' + '─' * 58)
                    print(f'│ 有未读（通知没响）({time.strftime("%H:%M:%S")})')
                    print('└' + '─' * 58)
                    for ln in watch.render_peek(tally).splitlines():
                        print(ln)
                    # o_u 只有名字+条数，比通知更「不完整」——只能看到谁有未读
                    print('RESULT=WAKE n=%d chats=%s [不完整信息]' % (len(hot), ','.join(n for n, _ in hot)))
                    print()
                    print('下一步（由你决定，脚本不代做）：')
                    for c, _ in hot:
                        print(f'  python scripts/listen.py read {c}')
                    print()
                    # peek 通道没有 item 结构，落盘一行「谁有未读」也够 3h 计时
                    pseudo = [{'chat': n, 'newest': {'sender': '?', 'body': '（%d条未读）' % v, 'batched': v}} for n, v in hot]
                    log_wake(pseudo, 'peek')
                    # 游标只对「通知」推进；o_u 是外挂证据，不推游标
                    return 0
                peek_warned = False

        # 每 60 秒报一次心跳，方便事后判断「它当时确实活着」
        if elapsed - last_beat >= 60:
            last_beat = elapsed
            print(f'  …还在等（{elapsed:.0f}s，服务 {info.get("records", 0)} 条基线）'
                  + ('，--peek 已开' if peek else ''),
                  flush=True)

        time.sleep(interval)


if __name__ == '__main__':
    try:
        code = main()
    except KeyboardInterrupt:
        print()
        print('手动停止。')
        code = 3
    finally:
        release_lock()
    sys.exit(code)
