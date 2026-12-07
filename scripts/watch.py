#!/usr/bin/env python3
"""等：把「有新消息」变成一条叫醒，而不是让你自己盯。

它解决什么
----------
`listen.py` 是「我看一眼现在什么情况」——每次都要进会话。
如果你要挂着等，就不能循环调它：

    每 5 秒 listen 一次
      → 屏幕不停闪
      → 每次进会话都标记已读
      → 把你要等的那个信号，自己抹掉了

`watch.py` 换了个观察对象：**它不碰手机，只读 PC 上的本地文件。**

    微信收到消息
      → 系统通知
      → SmsForwarder
      → wechat_notify_server.py 存成本地 JSONL
      → 本脚本 tail 这些文件   ← 只读磁盘，0 次 adb，0 次 dump

所以它转圈也不闪屏、不耗电、不抹未读。
**「轮询」在这里是轮询磁盘，不是轮询手机 —— 这个区别是全部意义所在。**

叫醒长什么样
------------
它不打印裸 JSON。裸 JSON 需要你再解释一遍，而解释正是要省的功夫。
它打印的是「已经替你读懂了」的一段：

    ┌─ 有动静 ─────────────────────────────
    │ 会话    联系人B
    │ 说了    在吗
    │ 通知    1 条（没合并）
    │
    │ 我上次读到  「昨天那事我再想想」  12-06 22:41
    │ 这条是新的  —— 基线里没有这句
    │
    │ 下一步  python scripts/listen.py read 联系人B
    └──────────────────────────────────────

关键是中间那两行：**它知道你的基线停在哪儿**，所以能告诉你
「这条是不是你还没读过的」。不知道基线的叫醒，等于只告诉你「有动静」，
你还是得自己判断要不要理它。

用法
----
    python scripts/watch.py --once                 检查一次就退出
    python scripts/watch.py                        一直等（Ctrl-C 停）
    python scripts/watch.py --chat 联系人B             只盯一个会话
    python scripts/watch.py --interval 3           磁盘轮询间隔（默认 2 秒）
    python scripts/watch.py --all                  连已经读过的也报（调试用）
    python scripts/watch.py --reset                把「已看到哪儿」推到现在
    python scripts/watch.py --json                 输出机器可读的 JSON

退出码 / 标记
-------------
    RESULT=WAKE n=<条数>      有需要你处理的新消息
    RESULT=IDLE               没有
    RESULT=NOLINK             通知通道没数据（服务没起，或没配 adb reverse）

`RESULT=NOLINK` 值得单独说：它的意思是**通知链路根本没通**，
不是「没人给你发消息」。分不清这两件事，会让你以为世界很安静。
"""

import json
import os
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

ROOT = Path(__file__).resolve().parent.parent

# 通知服务写在这里，路径规则必须和 wechat_notify_server.py 完全一致
NOTIFY_DIR = Path(os.environ.get('WECHAT_NOTIFY_DIR')
                  or ROOT / 'data' / 'wechat-notify')

# 和 listen.py 共用的基线。**只读，不写** —— 写状态是 listen 的事，
# 一个观察工具去改状态，会让「谁动了数据」变得说不清。
STATE = Path(__file__).resolve().parent / '.listen_state.json'

# 「已经看到哪儿」。存在本地，删掉就等于重新看一遍历史通知。
CURSOR = Path(__file__).resolve().parent / '.watch_cursor.json'

# 通知正文尾部至少要这么长才敢用来比对基线，
# 太短的（「嗯」「在吗」）到处都是，比对没有意义。
MIN_MATCH = 12


# ---------------------------------------------------------------------------
# 通知文件
# ---------------------------------------------------------------------------

def file_for(chat):
    """会话名 → JSONL 文件名。

    必须和 wechat_notify_server.Store.file_for 一致：
    中文会话名编成十六进制，避免路径里的非法字符。
    """
    return NOTIFY_DIR / (chat.encode('utf-8').hex()[:120] + '.jsonl')


def load_index():
    p = NOTIFY_DIR / 'index.json'
    try:
        return json.loads(p.read_text('utf-8'))
    except (OSError, json.JSONDecodeError):
        return {'chats': {}}


def read_records(chat):
    """读一个会话的全部通知记录。半截行跳过（写入中途崩溃留下的）。"""
    p = file_for(chat)
    if not p.exists():
        return []
    out = []
    try:
        text = p.read_text('utf-8')
    except OSError:
        return []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


# ---------------------------------------------------------------------------
# 游标：已经叫醒过的，不要重复叫
# ---------------------------------------------------------------------------

def load_cursor():
    try:
        return json.loads(CURSOR.read_text('utf-8'))
    except (OSError, json.JSONDecodeError):
        return {}


def save_cursor(cur):
    try:
        CURSOR.write_text(json.dumps(cur, ensure_ascii=False, indent=2),
                          encoding='utf-8')
    except OSError:
        pass          # 游标存不下不算致命，最多下次重复叫一次


# ---------------------------------------------------------------------------
# 基线：判断「这条我读过没有」
# ---------------------------------------------------------------------------

def load_baseline():
    """读 listen 的状态文件。读不到就当空 —— 但会明确说出来。"""
    try:
        return json.loads(STATE.read_text('utf-8'))
    except (OSError, json.JSONDecodeError):
        return {}


def baseline_of(state, chat):
    v = state.get(chat)
    if not isinstance(v, dict):
        return None, []
    return v, (v.get('messages') or [])


def seen_before(body, msgs):
    """这条通知的内容，基线里有没有。

    两种判据，从严到宽：
      1. 完全相等 —— 可信
      2. 通知把长消息截断了，用尾部 >= MIN_MATCH 字符比对

    **返回 'exact' / 'suffix' / None。**
    不返回 True/False，是因为「截断匹配」比「完全相等」弱，
    调用方有权知道这一点（输出的措辞会不一样）。
    """
    if not body or not msgs:
        return None

    for m in msgs:
        if m.get('text') == body:
            return 'exact'

    if len(body) >= MIN_MATCH:
        tail = body[-MIN_MATCH:]
        for m in msgs:
            t = m.get('text') or ''
            if len(t) >= MIN_MATCH and t.endswith(tail):
                return 'suffix'
    return None


# ---------------------------------------------------------------------------
# 挑出「值得叫醒」的
# ---------------------------------------------------------------------------

def collect(chat_filter=None, include_seen=False, reset=False):
    """返回 (items, status)。

        status: 'ok' | 'nolink' | 'nochange'
    """
    idx = load_index()
    chats = list((idx.get('chats') or {}).keys())

    if not chats:
        return [], 'nolink'

    state = load_baseline()
    cursor = load_cursor()
    items = []

    for chat in chats:
        if chat_filter and chat != chat_filter:
            continue

        recs = read_records(chat)
        if not recs:
            continue

        last_seen = cursor.get(chat, -1)
        fresh = [r for r in recs if int(r.get('receivedAt') or 0) > last_seen]

        if reset:
            if recs:
                cursor[chat] = int(recs[-1].get('receivedAt') or 0)
            continue

        if not fresh:
            continue

        base_val, base_msgs = baseline_of(state, chat)
        newest = fresh[-1]

        # 合并通知只报了条数时，正文可能只是最后一句 —— 仍然当作新的，
        # 因为「13 条拿不到」本身就是需要你进去看一眼的理由。
        verdict = seen_before(newest.get('body'), base_msgs)

        if verdict and not include_seen:
            # 已经读过了。游标推进，但不叫醒。
            cursor[chat] = int(newest.get('receivedAt') or 0)
            continue

        items.append({
            'chat': chat,
            'fresh': fresh,
            'newest': newest,
            'verdict': verdict,
            'baseline': base_val,
            'baseline_msgs': base_msgs,
        })
        cursor[chat] = int(newest.get('receivedAt') or 0)

    if not reset:
        save_cursor(cursor)

    return items, 'ok'


# ---------------------------------------------------------------------------
# 输出：这才是重点，不是裸 JSON
# ---------------------------------------------------------------------------

def fmt_clock(ms):
    try:
        return time.strftime('%m-%d %H:%M', time.localtime(int(ms) / 1000))
    except (ValueError, OSError, TypeError):
        return '?'


def render(item, json_mode=False):
    if json_mode:
        return json.dumps({
            'chat': item['chat'],
            'count': len(item['fresh']),
            'batched': item['newest'].get('batched') or 1,
            'sender': item['newest'].get('sender') or '',
            'body': item['newest'].get('body') or '',
            'receivedAt': item['newest'].get('receivedAt'),
            'baseline_last': ((item['baseline_msgs'] or [{}])[-1].get('text')
                              if item['baseline_msgs'] else None),
            'baseline_has_it': item['verdict'],
        }, ensure_ascii=False)

    n = item['newest']
    chat = item['chat']
    body = (n.get('body') or '').strip()
    sender = (n.get('sender') or '').strip()
    batched = int(n.get('batched') or 1)
    got = len(item['fresh'])

    lines = []
    lines.append('┌─ 有动静 ' + '─' * 42)
    lines.append(f'│ 会话    {chat}')

    if sender:
        lines.append(f'│ 说了    {sender}: {body}')
    else:
        lines.append(f'│ 说了    {body}')

    if batched > 1:
        lines.append(f'│ 通知    {batched} 条合并成一条 —— 有 {batched - 1} 条内容拿不到')
        lines.append('│         （不是丢消息，是通知天然只带最后一句）')
    else:
        lines.append(f'│ 通知    {got} 条')

    if got > 1:
        lines.append(f'│ 累计    这次一共 {got} 条新通知')

    lines.append('│')

    msgs = item['baseline_msgs']
    if msgs:
        last = msgs[-1]
        when = fmt_clock(item['baseline'].get('at'))
        lines.append(f'│ 我上次读到  {(last.get("text") or "")[:30]!r}  {when}')
        lines.append(f'│ 基线       {len(msgs)} 条')
        if item['verdict'] == 'exact':
            lines.append('│ 这条       **已经在基线里了**（完全一致）')
        elif item['verdict'] == 'suffix':
            lines.append('│ 这条       基线里像是有（尾部匹配，可能是同一条被截断了）')
        else:
            lines.append('│ 这条       基线里没有 —— 是新的')
    else:
        lines.append('│ 我上次读到  （没有基线）')
        lines.append('│ 这条       无法判断新旧 —— 没建基线时「有动静」就是全部信息')
        lines.append('│            先建基线: python scripts/history.py --import --chat ' + chat)

    lines.append('│')
    lines.append(f'│ 下一步  python scripts/listen.py read {chat}')
    if batched > 1:
        lines.append(f'│         合并了 {batched} 条，read 一次可能不够，看 gap_level 要不要 catchup')
    lines.append('└' + '─' * 50)
    return '\n'.join(lines)


def emit(items, json_mode=False):
    if json_mode:
        # 机器模式下**任何情况都要有输出**。空输出会让调用方分不清
        # 「没有新消息」和「脚本崩了」—— 这正是本项目一直在防的那类歧义。
        print(json.dumps({'status': 'wake' if items else 'idle',
                          'items': [json.loads(render(i, True)) for i in items]},
                         ensure_ascii=False, indent=2))
    else:
        for it in items:
            print(render(it))
            print()

    print(f'RESULT=WAKE n={len(items)}' if items else 'RESULT=IDLE')


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def _usage():
    print(__doc__)


def one_shot(chat, include_seen, reset, json_mode):
    items, status = collect(chat, include_seen, reset)

    if status == 'nolink':
        if json_mode:
            print(json.dumps({'status': 'nolink', 'items': []},
                             ensure_ascii=False))
        else:
            print(f'❌ 通知通道没有数据: {NOTIFY_DIR}')
            print()
            print('  这有两种可能，必须分清：')
            print()
            print('    A. 服务没起 → 先开一个进程:')
            print('         python scripts/notify/wechat_notify_server.py')
            print()
            print('    B. 服务起了但手机没连上 → 补 adb reverse:')
            print('         adb reverse tcp:18790 tcp:18790')
            print()
            print('  只有这两样都做了，微信来消息时才会在这里冒出文件。')
            print('  **「没有文件」不等于「没人给你发消息」。**')
        print('RESULT=NOLINK')
        return 2

    if reset:
        print('✅ 游标已推到当前末尾。下次只看这之后的新通知。')
        return 0

    emit(items, json_mode)
    return 0 if not items else 0


def loop(chat, include_seen, interval):
    print(f'在看 {NOTIFY_DIR}')
    print(f'每 {interval} 秒读一次磁盘（不碰手机，不闪屏，不抹未读）')
    print('Ctrl-C 停')
    print()

    seen = 0
    try:
        while True:
            items, status = collect(chat, include_seen)
            if status == 'nolink':
                if seen == 0:
                    print(f'⚠ 还没有通知数据。确认服务起了、adb reverse 做了。')
                    seen = 1
            elif items:
                emit(items)
                seen = 2
            time.sleep(interval)
    except KeyboardInterrupt:
        print()
        print('停了。')
        return 0


def main():
    args = sys.argv[1:]

    if not args or '-h' in args or '--help' in args:
        _usage()
        return 1 if not args else 0

    chat = None
    include_seen = False
    reset = False
    json_mode = False
    once = False
    interval = 2.0

    i = 0
    while i < len(args):
        a = args[i]
        if a == '--chat':
            i += 1
            if i >= len(args):
                print('❌ --chat 后面要跟会话名')
                return 1
            chat = args[i]
        elif a == '--interval':
            i += 1
            try:
                interval = max(1.0, float(args[i]))
            except (IndexError, ValueError):
                print('❌ --interval 后面要跟秒数（>=1）')
                return 1
        elif a == '--all':
            include_seen = True
        elif a == '--reset':
            reset = True
        elif a == '--json':
            json_mode = True
        elif a == '--once':
            once = True
        else:
            print(f'❌ 不认识的选项 {a!r}')
            return 1
        i += 1

    if once or reset or json_mode:
        return one_shot(chat, include_seen, reset, json_mode)
    return loop(chat, include_seen, interval)


if __name__ == '__main__':
    sys.exit(main())
