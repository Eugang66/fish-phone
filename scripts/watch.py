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
    python scripts/watch.py --peek                 额外查一次 o_u 未读数（会碰手机）
    python scripts/watch.py --all                  连已经读过的也报（调试用）
    python scripts/watch.py --reset                把「已看到哪儿」推到现在
    python scripts/watch.py --json                 输出机器可读的 JSON

退出码 / 标记
-------------
    RESULT=WAKE n=<条数>      有需要你处理的新消息
    RESULT=IDLE               确认没有新的（通知通道读到了，且没有新东西）
    RESULT=UNKNOWN            不知道 —— 通道不全，**不等于没人找你**
    RESULT=NOLINK             通知通道没数据（服务没起，或没配 adb reverse）

`RESULT=NOLINK` 值得单独说：它的意思是**通知链路根本没通**，
不是「没人给你发消息」。分不清这两件事，会让你以为世界很安静。

`--peek` 是第二路眼睛：通知通道有个盲区 —— 你正开着某个会话时，
那个会话的通知会被系统撤回，于是通知沉默、watch 报安静，而手机上有未读。
`--peek` 会额外 dump 一次会话列表读 o_u（约 1.6 秒，会碰手机），
用来确认「真的没人找我」。默认不碰手机，所以挂机时是 0 成本。
"""

import json
import os
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)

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
# 第二路：看一眼手机的未读数（--peek 才用，默认不碰手机）
# ---------------------------------------------------------------------------
#
# ★ 这就是第四轮测试说的「watch 缺的那一路」★
#
# 通知通道有个天生的盲区：
#   你正在微信前台看某个会话时，那个会话的通知会被系统撤回。
#   于是通知通道对此沉默，watch 报 IDLE，而手机上有 6 条未读。
#
# o_u（会话列表上的未读角标）恰好补这个盲区 —— 它不需要通知，
# 只要没进去读过，数字就在。
#
# 但读 o_u 必须 dump 一次会话列表（实测约 1.6 秒），
# 这会打破 watch「0 次 adb、不闪屏」的性质。所以：
#
#   默认      → 只读磁盘，划算，可以挂一整天
#   --peek    → 额外 dump 一次列表，读 o_u。手动用，别放进循环
#
# 这是刻意的取舍：**挂机和准确性不能同时最大化，让使用者自己选。**


def peek_unread(chat_filter=None):
    """dump 一次会话列表，返回 [(会话名, o_u)]。不进任何会话。

    返回 None 表示**当前不在会话列表页**（在聊天页 / 别的 App），
    此时读不到 o_u —— 这必须和「没有未读」区分开。

    走 listen.unread_count 而不是自己解析，是因为 o_u 和 kbq 的
    相对位置判据（|dy - 17| < 25）只有一处在维护，
    复制一份出来早晚会分叉。
    """
    try:
        import listen as L
        import send_v12 as V
    except Exception:
        return None

    try:
        xml = V.dump()
        if V.classify(xml) != 'wechat_list':
            return None
        ns = V.nodes(xml)
    except Exception:
        return None

    names = [n['text'].strip() for n in ns
             if n['rid'].split('/')[-1] == 'kbq' and n['text'].strip()]
    out = []
    for nm in names:
        if chat_filter and nm != chat_filter:
            continue
        try:
            ou = L.unread_count(nm)
        except Exception:
            ou = None
        out.append((nm, ou))
    return out


def render_peek(tally):
    """把 o_u 结果渲染成人话。tally 为 None 表示读不到。"""
    if tally is None:
        return ('｜ o_u    没查 —— 手机不在微信会话列表页，读不到未读数\n'
                '｜        （在聊天页 / 别的 App 时就是这种情况。\n'
                '｜         这**不代表没有未读**。）')
    hot = [(n, v) for n, v in tally if v]
    if not hot:
        return ('｜ o_u    列表上所有会话都没有未读角标\n'
                '｜        （这是「确认安静」的唯一证据 —— 通知通道给不了）')
    lines = ['｜ o_u    列表上有未读:']
    for n, v in hot:
        lines.append(f'｜          {n}  {v} 条')
    return '\n'.join(lines)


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
    """挑出「值得叫醒」的，但**不推进游标**。

        status: 'ok' | 'nolink' | 'nochange'

    ★ 为什么这里不推进游标（第四轮测试的教训）★

    原来的写法在 `collect()` 里就 `cursor[chat] = …` 并 `save_cursor()`，
    而调用方是「收集 → 打印」。一旦打印没送出去（见 emit() 的注释），
    游标已经前进了 → **那次叫醒永久丢失，而且不可重放**。

        叫醒产生 → 打印进缓冲没发出去 → 游标已推进 → 之后永远 IDLE

    正确的次序是「**先让调用方成功输出，再提交游标**」。
    所以这里只返回候选，游标由调用方在输出之后显式提交（commit_cursor）。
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
                pending = cursor.setdefault('__reset__', {})
                pending[chat] = int(recs[-1].get('receivedAt') or 0)
            continue

        # ★ 自检 / 探测请求不许叫醒人（第八轮）★
        #
        # 第八轮实测：为了确认服务活着，跑了一次
        #   Invoke-WebRequest POST / '{"chat":"链路自检","text":"probe"}'
        # 结果 wait_wake 立刻 WAKE 退出，把自检当成了新消息。
        #
        # 这不是使用者的错 —— **任何链路自检都会干这件事**，
        # 于是「我想确认它好不好」本身变成了「吵醒自己一次」。
        # 时间一长，人会因为怕吵而不敢自检；而不敢自检的系统，
        # 出问题时你也不知道它是坏了还是没消息。
        #
        # 判据用 rec['source']：服务端一直有写这个字段（默认 'smsforwarder'），
        # 只是从前没人读它。现在约定：
        #   source 以 'probe' 开头 → 这是自检，只归档，不叫醒
        #
        # 为什么在 watch 侧过滤而不是服务端丢弃：
        #   · 归档留下来，事后能查「当时确实发过一次自检」
        #   · 服务端保持「照单全收」，不改它的语义
        #   · 过滤规则放在「谁被叫醒」这一侧，才符合直觉
        fresh = [r for r in fresh
                 if not str(r.get('source') or '').startswith('probe')]

        if not fresh:
            continue

        base_val, base_msgs = baseline_of(state, chat)
        newest = fresh[-1]

        # 合并通知只报了条数时，正文可能只是最后一句 —— 仍然当作新的，
        # 因为「13 条拿不到」本身就是需要你进去看一眼的理由。
        verdict = seen_before(newest.get('body'), base_msgs)

        if verdict and not include_seen:
            # 已经读过了。游标要推进，但不叫醒。
            # 这条也要延后提交 —— 否则「已读的消息」和「新消息」的提交时机
            # 不一致，会让游标语义变得难懂。
            silent = cursor.setdefault('__silent__', {})
            silent[chat] = int(newest.get('receivedAt') or 0)
            continue

        items.append({
            'chat': chat,
            'fresh': fresh,
            'newest': newest,
            'verdict': verdict,
            'baseline': base_val,
            'baseline_msgs': base_msgs,
        })

    return items, 'ok'


def commit_cursor(items, reset=False):
    """在**输出成功之后**调用，把游标推到这批消息的位置。

    分成两步是为了让「提交」成为一个可以被跳过的动作：
    输出失败了就不提交，下次还会再叫醒一次 —— 宁可重复叫醒，
    不可静默丢失。重复叫醒的代价是多看一眼，丢失的代价是「世界很安静」。
    """
    cursor = load_cursor()

    if reset:
        for chat, v in (cursor.pop('__reset__', {}) or {}).items():
            cursor[chat] = v
        save_cursor(cursor)
        return

    for item in items:
        cursor[item['chat']] = int(item['newest'].get('receivedAt') or 0)
    for chat, v in (cursor.pop('__silent__', {}) or {}).items():
        cursor[chat] = v
    save_cursor(cursor)


# ---------------------------------------------------------------------------
# 输出：这才是重点，不是裸 JSON
# ---------------------------------------------------------------------------

def fmt_clock(ms):
    try:
        return time.strftime('%m-%d %H:%M', time.localtime(int(ms) / 1000))
    except (ValueError, OSError, TypeError):
        return '?'


def render(item, json_mode=False, peek=None):
    if json_mode:
        d = {
            'chat': item['chat'],
            'count': len(item['fresh']),
            'batched': item['newest'].get('batched') or 1,
            'sender': item['newest'].get('sender') or '',
            'body': item['newest'].get('body') or '',
            'receivedAt': item['newest'].get('receivedAt'),
            'baseline_last': ((item['baseline_msgs'] or [{}])[-1].get('text')
                              if item['baseline_msgs'] else None),
            'baseline_has_it': item['verdict'],
        }
        if peek is not None:
            d['unread'] = {n: v for n, v in peek}
        return json.dumps(d, ensure_ascii=False)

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

    # 第二路（--peek 才有）：截图一样快的「列表上有几个未读」
    if peek is not None:
        for ln in render_peek(peek).splitlines():
            lines.append(ln)
        lines.append('│')

    lines.append(f'│ 下一步  python scripts/listen.py read {chat}')
    if batched > 1:
        lines.append(f'│         合并了 {batched} 条，read 一次可能不够，看 gap_level 要不要 catchup')
    lines.append('└' + '─' * 50)
    return '\n'.join(lines)


def emit(items, json_mode=False, status='ok', peek=None):
    """打印结果，并**强制刷新**。返回是否输出成功。

    ★ 为什么每行都要 flush=True（第四轮测试的教训）★

    Python 的 stdout 在**非 TTY**（管道 / 后台任务 / AI 的工具调用）下
    默认是**块缓冲**：print 的内容先进内存缓冲区，攒够 8KB 才真正写出去。

    而 AI 跑 watch 的方式正是「后台任务 + 读输出」，天然是管道。
    于是出现了这个极坏的组合：

        通知到达 → 叫醒产生 → print 进缓冲区（没发出去）
                 → 游标推进（collect 里已经存盘）
                 → AI 去读输出：什么都没有
                 → 之后任何 --once 都是 IDLE

    用户看到的是「watch 说没有新通知」，而手机上有 6 条未读。

    测试者实测：加 `python -u` 后 3 秒内就打印出完整块。
    但**不能指望使用者永远记得加 -u** —— 正确做法是脚本自己保证。

    flush 之外还要把「输出成功」作为提交游标的前提（见 commit_cursor）。

    ★ IDLE 与 UNKNOWN 的区别（同样来自第四轮测试）★

        RESULT=IDLE      通知通道正常读到了，且没有新东西
                         → 这是一个**证据**，可以相信「没人找我」

        RESULT=UNKNOWN   通道不全（没有会话索引 / 没调 --peek 时 o_u 未知）
                         → 这不是「没人找你」，是「不知道」

    原来两种情况都打 IDLE，于是「不知道」被读成了「安静」。
    这个项目一直在防「看起来成功」，这就是它的通知版。
    """
    try:
        if json_mode:
            # 机器模式下**任何情况都要有输出**。空输出会让调用方分不清
            # 「没有新消息」和「脚本崩了」—— 这正是本项目一直在防的那类歧义。
            payload = {
                'status': 'wake' if items else (
                    'unknown' if status != 'ok' else 'idle'),
                'items': [json.loads(render(i, True, peek)) for i in items],
            }
            if peek is not None:
                payload['unread'] = [{'chat': n, 'count': v} for n, v in peek]
            elif status == 'ok':
                payload['unread_checked'] = False
            print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
        else:
            for it in items:
                print(render(it, False, peek), flush=True)
                print(flush=True)

            if not items and peek is not None:
                # 没有通知，但看过 o_u —— 把它也交出去，
                # 否则「通知没来但列表上有未读」这个最关键的信息会丢。
                print('┌─ 没等到通知 ' + '─' * 40, flush=True)
                for ln in render_peek(peek).splitlines():
                    print(ln, flush=True)
                print('└' + '─' * 50, flush=True)

        if items:
            print(f'RESULT=WAKE n={len(items)}', flush=True)
        elif status != 'ok':
            print('RESULT=UNKNOWN', flush=True)
            print('  通知通道没有数据源 —— 这不等于「没人找你」，', flush=True)
            print('  是「不知道」。确认服务起了、adb reverse 做了。', flush=True)
        elif peek is None:
            # 没通知、也没查 o_u。这时只能诚实地说「只看了通知这一路」。
            print('RESULT=IDLE', flush=True)
            print('  （这次只检查了通知通道，没有查 o_u 未读数。'
                  '要确认「真的没人找我」，加 --peek。）', flush=True)
        elif peek is not None:
            # ★ 有 peek 结果时，要看 peek 里有没有未读（第六轮 BUG-03）★
            #
            # 第六轮的坑：这里原来是 `else: print('RESULT=IDLE')` ——
            # 只要「没通知 + 有 peek」就一律 IDLE，**不管 peek 里有没有未读**。
            # 于是同一时刻同一份数据，屏幕上印着
            #     ｜ o_u    列表上有未读:
            #     ｜          联系人B  2 条
            # 结论却是 RESULT=IDLE（确认安静）。**打印和结论脱钩了。**
            #
            # 而 loop() 里对比的那半边（我第五轮修的）是对的，会报
            # RESULT=WAKE n=1 —— 同一份数据，两种模式给出相反结论。
            #
            # 这是同类问题第三次复发，位置越来越靠后：
            #   第四轮：IDLE 和 UNKNOWN 混在一起（emit 拆开了三态）
            #   第五轮：loop() 里 (tally or []) 把 None 压成 []（修了）
            #   第六轮：one_shot 走的这条 else 只看「有没有 peek」，不看内容（这次修）
            # 教训：**凡是「打印了什么」和「结论是什么」分开算的地方，就会脱钩。**
            # 所以这里的判据必须直接来自 peek 的内容，不能只看 peek 存不存在。
            hot = [(n, v) for n, v in peek if v]
            if hot:
                print(f'RESULT=WAKE n={len(hot)}', flush=True)
                print(f'  来源：o_u 未读角标（通知没响 —— 这本身就是异常）', flush=True)
                print('  通知通道和 o_u 不一致时，先信 o_u：它只在你没进去读过时才有数，',
                      flush=True)
                print('  而通知可能被你正开着的会话撤回了。', flush=True)
                print('  下一步：python scripts/listen.py read '
                      f'{hot[0][0]}', flush=True)
            else:
                # o_u 全部是 0/None → 这才是真的「确认安静」。
                # 注意 None（读不到角标）不算「没有未读」，但在这里
                # 整个列表都扫过了，个别会话读不到角标不影响整体结论；
                # 真正的「读不到」是 tally is None，上面已在 render_peek 里说了。
                print('RESULT=IDLE', flush=True)
                print('  通知没有，列表上的未读角标也没有 —— 两条通道都说安静。',
                      flush=True)
        return True
    except (BrokenPipeError, OSError) as exc:
        # 输出管道断了（调用方挂了）。**不提交游标** —— 下次还会再叫醒，
        # 宁可重复叫醒，不可静默丢失。
        try:
            print(f'⚠ 输出失败（{exc.__class__.__name__}），本次不推进游标，'
                  f'下次会重新叫醒', file=sys.stderr, flush=True)
        except Exception:
            pass
        return False


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def _usage():
    print(__doc__)


def one_shot(chat, include_seen, reset, json_mode, peek=False):
    items, status = collect(chat, include_seen, reset)

    if reset:
        commit_cursor([], reset=True)
        print('✅ 游标已推到当前末尾。下次只看这之后的新通知。', flush=True)
        return 0

    # 第二路：没通知的时候更要问 o_u ——
    # 「通知通道说没事」和「手机上真的没事」是两回事。
    tally = peek_unread(chat) if peek else None

    if status == 'nolink' and not items:
        if json_mode:
            payload = {'status': 'nolink', 'items': [], 'notify_dir': str(NOTIFY_DIR)}
            if tally is not None:
                payload['unread'] = [{'chat': n, 'count': v} for n, v in tally]
            print(json.dumps(payload, ensure_ascii=False), flush=True)
        else:
            print(f'❌ 通知通道没有数据: {NOTIFY_DIR}', flush=True)
            print(flush=True)
            print('  这有两种可能，必须分清：', flush=True)
            print(flush=True)
            print('    A. 服务没起 → 先开一个进程:', flush=True)
            print('         python scripts/notify/wechat_notify_server.py', flush=True)
            print(flush=True)
            print('    B. 服务起了但手机没连上 → 补 adb reverse:', flush=True)
            print('         adb reverse tcp:18790 tcp:18790', flush=True)
            print(flush=True)
            print('  只有这两样都做了，微信来消息时才会在这里冒出文件。', flush=True)
            print('  **「没有文件」不等于「没人给你发消息」。**', flush=True)

            if tally is not None:
                print(flush=True)
                print('  不过你用了 --peek，手机那边我看到的是：', flush=True)
                for ln in render_peek(tally).splitlines():
                    print(ln, flush=True)
        print('RESULT=NOLINK', flush=True)
        return 2

    # 通知通道是通的（或至少读到了索引）→ IDLE 才有意义
    if emit(items, json_mode, status='ok', peek=tally):
        commit_cursor(items)
        return 0
    # 输出失败：不提交游标（下次还会叫醒），并用非零退出码告诉调用方
    # 「这次没交付成功」，而不是假装成功。
    print('RESULT=EMIT_FAILED', file=sys.stderr, flush=True)
    return 3


def loop(chat, include_seen, interval, peek=False):
    print(f'在看 {NOTIFY_DIR}', flush=True)
    print(f'每 {interval} 秒读一次磁盘（不碰手机，不闪屏，不抹未读）', flush=True)
    if peek:
        print('★ --peek 已开：每轮会额外 dump 一次会话列表读 o_u'
              f'（约 1.6 秒，会碰手机）', flush=True)
    print('Ctrl-C 停', flush=True)
    print(flush=True)

    seen = 0
    try:
        while True:
            items, status = collect(chat, include_seen)

            if status == 'nolink':
                # 通道没通时，peek 是唯一的眼睛
                if seen == 0:
                    print('⚠ 还没有通知数据。确认服务起了、adb reverse 做了。',
                          flush=True)
                    if peek:
                        for ln in render_peek(peek_unread(chat)).splitlines():
                            print(ln, flush=True)
                    seen = 1
            elif items:
                # 同一个次序：输出成功才提交，失败就保持游标等下一轮重发。
                if emit(items):
                    commit_cursor(items)
                seen = 2
            else:
                # 每轮提交「已读消息」的游标（它们不需要叫醒，但要记账），
                # 否则同一批已读消息会每轮都被扫一遍。
                commit_cursor([])
                if peek:
                    tally = peek_unread(chat)
                    if tally is None:
                        # ★ 读不到 ≠ 没有未读（第五轮 P0-3）★
                        #
                        # 第五轮的坑：这里原来是 `(tally or [])` ——
                        # 把「手机不在列表页，读不到 o_u」（None）
                        # 和「列表上确实没有未读」（[]）压成了一回事。
                        # 于是主通道（通知）断了、副通道（--peek）也报安静，
                        # 整个 watch 看起来一切正常 —— 而手机上有 6 条未读。
                        # 这正是本项目最怕的「看起来成功」。
                        #
                        # 同一轮提交里 one_shot() 已经用 `if tally is not None`
                        # 处理对了，唯独 loop() 漏了 —— 一个对、一个错，
                        # 第五轮的 AI 正好只挂了 loop()，直接踩中。
                        #
                        # 修复原则（本项目铁律）：「不知道」永远不能等于
                        # 「确认安静」。None 就是 None，绝不 or []。
                        print('⚠ o_u 读不到 —— 微信不在会话列表页'
                              '（在聊天页 / 别的 App）', flush=True)
                        print('  这**不代表**没有未读 —— 如果你正开着某个会话，'
                              '那个会话的通知已经被系统撤回了。', flush=True)
                        print('  两条通道此刻都不可信。', flush=True)
                        print('  下一步：退出聊天页到微信列表，再 --peek 一次；'
                              '或直接 listen 进去看。', flush=True)
                        print('RESULT=UNKNOWN', flush=True)
                        seen = 3
                    else:
                        hot = [(n, v) for n, v in tally if v]
                        if hot:
                            # 通知没响，但列表上有未读 —— 这正是通知通道的盲区
                            # （你正开着那个会话时通知会被撤回）。
                            print('┌─ 有未读（通知没响）' + '─' * 33, flush=True)
                            for ln in render_peek(tally).splitlines():
                                print(ln, flush=True)
                            print('│', flush=True)
                            print(f'│ 下一步  python scripts/listen.py read {hot[0][0]}',
                                  flush=True)
                            print('└' + '─' * 50, flush=True)
                            print('RESULT=WAKE n=%d' % len(hot), flush=True)
                            seen = 2
            time.sleep(interval)
    except KeyboardInterrupt:
        print(flush=True)
        print('停了。', flush=True)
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
    peek = False
    interval = 2.0

    i = 0
    while i < len(args):
        a = args[i]
        if a == '--chat':
            i += 1
            if i >= len(args):
                print('❌ --chat 后面要跟会话名', flush=True)
                return 1
            chat = args[i]
        elif a == '--interval':
            i += 1
            try:
                interval = max(1.0, float(args[i]))
            except (IndexError, ValueError):
                print('❌ --interval 后面要跟秒数（>=1）', flush=True)
                return 1
        elif a == '--all':
            include_seen = True
        elif a == '--reset':
            reset = True
        elif a == '--json':
            json_mode = True
        elif a == '--once':
            once = True
        elif a == '--peek':
            peek = True
        else:
            print(f'❌ 不认识的选项 {a!r}', flush=True)
            return 1
        i += 1

    if once or reset or json_mode:
        return one_shot(chat, include_seen, reset, json_mode, peek)
    return loop(chat, include_seen, interval, peek)


if __name__ == '__main__':
    sys.exit(main())
