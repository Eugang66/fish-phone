#!/usr/bin/env python3
"""基线：把完整历史灌进 listen 的状态文件。

为什么需要这个文件
------------------
`listen` 判断「接不接得上」靠的是「上次读到哪里」。状态为空时：

    prev = []
    → find_overlap 返回 0
    → gap_level = 'first'
    → catchup 的 anchors 里没有「上次读到的那条」
    → 滚满 max_rounds 也 connected=False

也就是说：**没有基线，catchup 必然失败**，而且失败得毫无信息量 ——
它不会告诉你「你缺基线」，只会说「没接上」。

这一段在 TEST_ROUND4 里被误诊过：
    现象  rounds=0, connected=True，看起来「补完了」
    真相  锚点用的是「状态里最新的那条」，而回家重进会自动回到最新屏幕，
          那条永远在屏幕上，所以第一轮就停 —— 什么都没补。
    修法  不是换锚点（那会引入新问题），而是**先保证基线存在**。

所以这个脚本做减法：
    它不判断、不补拉、不猜。它只做一件事 ——
    把已经读到的完整历史，按时序写成 listen 认识的状态。

数据从哪来
----------
优先读 `wechat_read/` 下的产物，按可靠性排序：

    1. android_clean.json   ← clean_final.py 清洗过，去掉了 xml 噪音
    2. android_messages.json ← hook_final.py 的原始产物

两个都没有就明确报错，并告诉你怎么生成。**不要自己造数据。**

用法
----
    python scripts/history.py --import --chat 会话名
    python scripts/history.py --status
    python scripts/history.py --import --chat 会话名 --from 某个.json

    --dry    只报告「会导入多少条」，不写状态文件
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.stdout.reconfigure(encoding='utf-8')

import listen as L

READ_DIR = Path(__file__).parent / 'wechat_read'

# 清洗后产物的优先级：先信 clean，它已经处理过 xml
SOURCES = ('android_clean.json', 'android_messages.json')

# 非文本消息的占位符。**不能丢**：丢了就分不清「这里本来有张图」
# 和「这里什么都没有」，补拉时会以为缺口更大。
PLACEHOLDER = {
    'image': '[图片]',
    'emoji': '[表情]',
    'appmsg': '[链接/文件]',
    'voip': '[通话]',
    'xml': '[xml]',
}

# 导入后最多留多少条。和 listen.put_state 的 [-60:] 保持一致，
# 否则「导入 800 条」和「listen 只留 60 条」会互相打架。
KEEP = 60


def _pick_source(explicit=None):
    """找一个可用的历史文件。返回 (路径, 解析函数) 或 (None, None)。"""
    if explicit:
        p = Path(explicit)
        if not p.exists():
            print(f'❌ 指定的文件不存在: {p}')
            return None, None
        return p, _parse_any

    for name in SOURCES:
        p = READ_DIR / name
        if p.exists():
            return p, _parse_any
    return None, None


def _parse_any(path):
    """把任意一种产物格式统一成 [(content, who)]。

    两种格式的字段名不一样，这里做归一：
        android_clean.json     {sender_name, content, type}
        android_messages.json  {sender, content, type}
    """
    with open(path, encoding='utf-8') as f:
        d = json.load(f)

    if isinstance(d, list):
        raw = d
        target = None
    else:
        raw = d.get('messages') or []
        target = d.get('target')

    out = []
    for m in raw:
        if not isinstance(m, dict):
            continue

        who = (m.get('sender_name') or m.get('sender')
               or m.get('sender_wxid') or '')
        who = who.strip()

        t = (m.get('type') or 'text').lower()
        c = m.get('content')

        if c is None:
            continue

        # 非文本：换成占位符，保留位置
        if t in PLACEHOLDER:
            c = PLACEHOLDER[t]
        else:
            c = str(c).strip()
            # 剩下还以 < 开头的，基本是没被识别的 xml.
            # 丢掉它会把「这里有一条」变成「这里什么都没有」，所以也占位。
            if c.startswith('<'):
                c = '[xml]'

        if not c:
            continue

        out.append({'content': c, 'who': who or None})

    return out, target


def _to_messages(items):
    """转成 listen 认识的形状：[{text, y, mine, who}]。

    y 在这里没有真实含义 —— 导入的数据不是从屏幕上读的。
    但 overlap 的所有函数都要读 y，所以必须给一个**单调递增**的
    假值，让 `_ascending` 的软保险不误伤。

    为什么从 1 开始而不是 0：
        真实屏幕坐标不可能 <= 0，留个语义区分，
        以后看状态文件时一眼能认出「这段是导入的」。
    """
    msgs = []
    for i, it in enumerate(items):
        msgs.append({
            'text': it['content'],
            'y': i + 1,
            'mine': (it.get('who') == '我'),
            'who': it.get('who'),
        })
    return msgs


def do_import(chat, src=None, dry=False):
    path, parser = _pick_source(src)
    if path is None:
        print('❌ 找不到历史数据')
        print()
        print('   需要先跑这一步（会重启微信，约 90 秒）：')
        print('     python scripts/wechat_read/hook_final.py')
        print()
        print('   然后清洗（如果只跑过 hook，这步可以跳过，history 能直接读原始产物）：')
        print('     python scripts/wechat_read/clean_final.py')
        print()
        print(f'   查找位置: {READ_DIR}')
        print(f'   期望文件名: {", ".join(SOURCES)}')
        return 2

    items, target = parser(path)
    if not items:
        print(f'❌ {path.name} 里没有可用消息')
        return 2

    print(f'=== 导入基线 ===')
    print(f'  来源: {path.name}')
    if target:
        print(f'  文件里的会话: {target!r}')
        if chat and target != chat:
            print()
            print(f'  ⚠ 你指定的是 {chat!r}，文件里是 {target!r}')
            print('    继续导入会把 A 会话的历史写进 B 会话的基线。')
            print('    确认是对的再加 --force，或者先跑一次对应会话的 hook。')
            if not getattr(do_import, '_force', False):
                return 2
    print(f'  解析出: {len(items)} 条')

    # ★ 顺序是「按文件顺序」假设的，没有时间戳可校验 ★
    #
    # hook 的产物只有 {sender, content, type}，**不带时间戳**，
    # 所以这里无法验证「文件里的顺序是不是真的旧→新」。
    # 而状态数组的末端必须是「最新」的那条（gap 判定只看尾部），
    # 一旦顺序反了，基线尾部就是错的，之后每次 listen 都会报 gap=real
    # —— 而且条数检查发现不了。
    #
    # 不假装能校验，但必须说出来。（第四轮测试的建议）
    print()
    print('  ⚠ 产物没有时间戳，顺序只能按文件排列假设（旧→新）')
    print('    如果 hook 输出的是倒序，基线尾部会变成最旧的那条，')
    print('    之后每次 listen 都会报 gap=real。')
    print('    验证办法：看状态尾部是不是你最近说过的话：')
    print('      python scripts/history.py --status')

    incoming = _to_messages(items)

    prev = L.get_prev(chat)
    if prev:
        # 导入的是「更早」的内容 → 走滚回去的那条合并路径。
        # 这条路径的原则是「宁可少补，不可多存」：
        # 尾部接不上时只插 prev 没有的，绝不动 prev。
        import overlap as OV
        merged = OV.merge_scrolled_back(prev, incoming)
        print(f'  已有基线: {len(prev)} 条')
        print(f'  合并后:   {len(merged)} 条')
    else:
        merged = incoming
        print(f'  新建基线: {len(merged)} 条')

    # 只留最近 KEEP 条，和 listen.put_state 对齐
    kept = merged[-KEEP:]
    if len(kept) < len(merged):
        print(f'  截断到最近 {KEEP} 条（和状态文件一致）')

    if dry:
        print()
        print('  --dry：不写状态文件')
        print(f'  最早: {kept[0]["text"][:48]!r}')
        print(f'  最新: {kept[-1]["text"][:48]!r}')
        return 0

    # 直接写状态：不走 put_state，因为它会用 o_u=None 覆盖，
    # 而导入时 o_u 本来就该是 None（没进过会话列表读未读）。
    state = L.load_state()
    state[chat] = {
        'messages': kept,
        'at': int(time.time() * 1000),
        'o_u': None,
        'lastText': kept[-1]['text'] if kept else None,
        'source': 'history_import',
        'imported_from': path.name,
    }
    L.save_state(state)

    print()
    print(f'✅ 已写入 {L.STATE.name}')
    print(f'  会话: {chat}')
    print(f'  条数: {len(kept)}')
    print(f'  最早: {kept[0]["text"][:48]!r}')
    print(f'  最新: {kept[-1]["text"][:48]!r}')
    print()
    print('  下一步：')
    print(f'    python scripts/listen.py read {chat}')
    print('  现在 gap_level 应该是 none 或 self，不再是 first。')
    return 0


def do_status():
    state = L.load_state()
    if not state:
        print(f'状态文件为空或不存在: {L.STATE}')
        print()
        print('  没建基线 → catchup 必然 connected=false（不是坏了，是没起点）。')
        print('  建基线: python scripts/history.py --import --chat <会话名>')
        return 0

    print(f'=== {L.STATE.name} ===')
    print()
    for name, v in sorted(state.items()):
        msgs = v.get('messages') or []
        at = v.get('at')
        when = (time.strftime('%m-%d %H:%M', time.localtime(at / 1000))
                if at else '—')
        src = v.get('source') or 'listen'
        print(f'  {name}')
        print(f'    条数 {len(msgs):>3}   o_u {v.get("o_u") or "—"}   '
              f'最后写入 {when}   来源 {src}')
        if msgs:
            print(f'    最早 {msgs[0]["text"][:40]!r}')
            print(f'    最新 {msgs[-1]["text"][:40]!r}')
        print()
    return 0


def main():
    args = sys.argv[1:]

    if not args or args[0] in ('-h', '--help', 'help'):
        print(__doc__)
        return 1

    cmd = args[0]
    rest = args[1:]

    if cmd == '--status':
        return do_status()

    if cmd != '--import':
        print(f'❌ 不认识的参数 {cmd!r}')
        print()
        print('  用法:')
        print('    python scripts/history.py --import --chat <会话名>')
        print('    python scripts/history.py --status')
        return 1

    chat = None
    src = None
    dry = False
    i = 0
    while i < len(rest):
        a = rest[i]
        if a == '--chat':
            i += 1
            if i >= len(rest):
                print('❌ --chat 后面要跟会话名')
                return 1
            chat = rest[i]
        elif a == '--from':
            i += 1
            if i >= len(rest):
                print('❌ --from 后面要跟文件路径')
                return 1
            src = rest[i]
        elif a == '--dry':
            dry = True
        elif a == '--force':
            do_import._force = True
        else:
            print(f'❌ 不认识的选项 {a!r}')
            return 1
        i += 1

    if not chat:
        print('❌ 缺 --chat')
        print()
        print('  基线是按会话分开存的，必须先说清给哪个会话建。')
        print('  python scripts/history.py --import --chat 会话名')
        return 1

    return do_import(chat, src=src, dry=dry)


if __name__ == '__main__':
    sys.exit(main())
