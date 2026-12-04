#!/usr/bin/env python3
"""SmsForwarder 的 [msg] 载荷解析。

实测「应用通知」规则下，[msg] 是这样一个多行字符串：

    com.tencent.mm
    [8条]联系人A: 11
    联系人A
    UID：10216
    2026-12-02 21:42:48

五行固定含义：
    1. 包名
    2. 通知正文（微信自己拼的，形如 [N条]发送者: 内容）
    3. 通知标题 —— 对微信就是会话名（群名或联系人）
    4. UID 行
    5. 收件时间

所以 chat 取第 3 行，text 取第 2 行，就能还原成接收端原本期望的结构。

这个模块是纯函数，方便单独测。
"""

from __future__ import annotations

import re

# 「UID：10216」这种行，中英文冒号都见过
UID_LINE = re.compile(r'^UID[：:]\s*\d+\s*$', re.IGNORECASE)
# 「2026-12-02 21:42:48」
TIME_LINE = re.compile(r'^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\s*$')

# 微信正文的合并前缀与发送者前缀
BATCH_PREFIX = re.compile(r'^\[(\d+)条\]\s*')


def is_smsforwarder_payload(text: str) -> bool:
    """是不是 SmsForwarder 那种多行载荷。

    判据是「含 UID 行」——这个标记在普通通知文本里几乎不会出现。
    """
    if not text or '\n' not in text:
        return False
    return any(UID_LINE.match(line) for line in text.splitlines())


def parse_smsforwarder_payload(text: str) -> dict:
    """把多行载荷拆成 {package, text, chat, time}。

    实测结构（从尾部往前读更稳）：

        com.tencent.mm          ← 包名
        [8条]联系人A: 11           ← 正文（可能多行）
        联系人A                    ← 会话名 / 通知标题
        UID：10216              ← 固定尾行
        2026-12-02 21:42:48     ← 固定尾行

    微信正文自己可能带换行，所以不能按固定行号取。
    做法：剥掉尾部的时间行和 UID 行，剩下的最后一行是会话名，
    再往前的全部是正文。
    """
    lines = [ln.rstrip() for ln in text.splitlines()]
    if not lines:
        return {}

    package = lines[0].strip()

    # 剥掉尾部的固定行，直到剩下正文和会话名
    rest = lines[1:]
    while rest and (not rest[-1].strip()
                    or UID_LINE.match(rest[-1])
                    or TIME_LINE.match(rest[-1])):
        rest.pop()

    # 剩下空 → 只有包名
    if not rest:
        return {'package': package, 'text': '', 'chat': '', 'uid_line': '', 'time_line': ''}

    # 最后一行是会话名，之前是正文
    chat = rest[-1].strip()
    content = [ln for ln in rest[:-1] if ln.strip()]

    return {
        'package': package,
        'text': '\n'.join(content).strip(),
        'chat': chat,
        'uid_line': '',
        'time_line': '',
    }


def split_wechat_text(text: str) -> tuple[int, str | None, str]:
    """拆微信正文：'[8条]联系人A: 11' → (8, '联系人A', '11')。

    发送者名可能含冒号，只按第一个 ': ' 切。
    """
    s = str(text or '')

    batched = 1
    rest = s
    m = BATCH_PREFIX.match(s)
    if m:
        batched = int(m.group(1)) or 1
        rest = s[m.end():]

    sep = rest.find(': ')
    if 0 < sep < 64:
        return batched, rest[:sep].strip(), rest[sep + 2:].strip()
    return batched, None, rest.strip()


if __name__ == '__main__':
    # 自测：用实测到的那条真实载荷
    sample = (
        'com.tencent.mm\n'
        '[8条]联系人A: 11\n'
        '联系人A\n'
        'UID：10216\n'
        '2026-12-02 21:42:48'
    )
    print('输入:')
    for ln in sample.splitlines():
        print('  ' + ln)
    print()

    print('是 SmsForwarder 载荷:', is_smsforwarder_payload(sample))
    r = parse_smsforwarder_payload(sample)
    print('解析结果:')
    for k, v in r.items():
        print(f'  {k:10} = {v!r}')
    print()

    b, sender, body = split_wechat_text(r['text'])
    print('微信正文拆分:')
    print(f'  合并条数 = {b}')
    print(f'  发送者   = {sender!r}')
    print(f'  内容     = {body!r}')
    print()

    # 群聊 + 内容自带换行的情况
    sample2 = (
        'com.tencent.mm\n'
        '[22条]成员己: 第一行\n'
        '第二行\n'
        '群聊A\n'
        'UID：10216\n'
        '2026-12-02 21:45:00'
    )
    print('多行正文用例:')
    r2 = parse_smsforwarder_payload(sample2)
    print(f'  chat = {r2["chat"]!r}')
    print(f'  text = {r2["text"]!r}')
    b2, sender2, body2 = split_wechat_text(r2['text'])
    print(f'  → {b2} 条 / {sender2!r} / {body2!r}')
