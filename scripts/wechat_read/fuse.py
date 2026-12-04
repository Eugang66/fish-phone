from pathlib import Path
"""融合两路数据，产出最终结果。

数据源：
  A. Frida hook → 58 条消息（完整文本，无时间）
  B. UI 树      → 28 条消息（有时间锚点 + 昵称）

融合策略：
  1. 用消息文本做匹配键
  2. B 的时间锚点按「顺序区间」分配给 A 的消息
  3. 昵称：B 有 sender 就用 B 的，否则查 wxid 映射

时间锚点的分配逻辑：
  B 的时序是 [时间1, msg1, msg2, 时间2, msg3, ...]
  → 时间1 覆盖 msg1..msg2
  A 的消息顺序和 B 一致（都是时间正序）
  → 用文本匹配定位，然后继承时间
"""

import json
import re
import sys
import time

sys.stdout.reconfigure(encoding='utf-8')

FRIDA = str(Path(__file__).parent) + r'\android_messages.json'
UI = str(Path(__file__).parent) + r'\ui_timeline.json'


def norm(s):
    """归一化文本用于匹配。"""
    s = (s or '').strip()
    s = re.sub(r'\s+', ' ', s)
    s = s.replace('\u2005', ' ')
    return s


def main():
    with open(FRIDA, encoding='utf-8') as f:
        fd = json.load(f)
    with open(UI, encoding='utf-8') as f:
        ud = json.load(f)

    fmsgs = fd['messages']
    timeline = ud['timeline']

    print('=== 数据源 ===')
    print('  Frida: %d 条' % len(fmsgs))
    print('  UI   : %d 条' % len(timeline))
    print()

    # 建立 UI 侧的「文本 → 时间 + 昵称」索引
    ui_index = {}
    for t in timeline:
        key = norm(t['content'])
        if key and key not in ui_index:
            ui_index[key] = {
                'time_marker': t.get('time_marker'),
                'sender_name': t.get('sender'),
            }

    print('=== 融合 ===')
    matched = 0
    merged = []
    for m in fmsgs:
        key = norm(m['content'])
        info = ui_index.get(key)

        rec = {
            'order': len(merged),
            'sender_wxid': m['sender'],
            'content': m['content'],
            'type': m['type'],
            'time_marker': None,
            'sender_name': None,
            'time_source': None,
        }

        if info:
            matched += 1
            rec['time_marker'] = info['time_marker']
            rec['sender_name'] = info['sender_name']
            rec['time_source'] = 'ui_tree'

        merged.append(rec)

    print('  文本匹配: %d / %d' % (matched, len(fmsgs)))
    print()

    # 补全时间锚点：用前一个已知锚点
    last_marker = None
    for r in merged:
        if r['time_marker']:
            last_marker = r['time_marker']
        elif last_marker:
            r['time_marker'] = last_marker
            r['time_source'] = 'inherited'

    # 补全昵称：用 wxid 映射（从 UI 侧收集）
    wxid_to_name = {}
    for r in merged:
        if r['sender_name'] and r['sender_wxid']:
            wxid_to_name.setdefault(r['sender_wxid'], r['sender_name'])

    print('=== wxid → 昵称 映射 ===')
    for w, n in wxid_to_name.items():
        print('  %-26s %r' % (w, n))
    print()

    for r in merged:
        if not r['sender_name']:
            r['sender_name'] = wxid_to_name.get(r['sender_wxid'])

    # 输出
    print('=== 最终结果 ===')
    for r in merged:
        print('  [%2d] %-16s %-10s %r'
              % (r['order'] + 1,
                 (r['time_marker'] or '-')[:16],
                 (r['sender_name'] or r['sender_wxid'])[:10],
                 r['content'][:45]))

    out = {
        'target': fd.get('target', '目标会话'),
        'fused_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'count': len(merged),
        'sources': {'frida': len(fmsgs), 'ui_tree': len(timeline)},
        'wxid_to_name': wxid_to_name,
        'messages': merged,
    }
    out_path = str(Path(__file__).parent) + r'\android_fused.json'
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print()
    print('保存: %s' % out_path)

    # 生成最终 TXT
    target = fd.get('target', '目标会话')
    txt = str(Path(__file__).parent) + r'\%s_完整导出.txt' % target
    with open(txt, 'w', encoding='utf-8') as f:
        f.write('# 会话: %s\n' % target)
        f.write('# 来源: Android（Frida hook + UI 树融合）\n')
        f.write('# 消息: %d 条\n' % len(merged))
        f.write('# 时间: 部分来自 UI 树锚点\n')
        f.write('# 导出: %s\n\n' % time.strftime('%Y-%m-%d %H:%M:%S'))
        for r in merged:
            name = r['sender_name'] or r['sender_wxid']
            ts = r['time_marker'] or ''
            if r['type'] == 'xml':
                body = '[XML/图片/表情消息]'
            else:
                body = r['content']
            if ts:
                f.write('[%s] %s: %s\n' % (ts, name, body))
            else:
                f.write('%s: %s\n' % (name, body))

    print('TXT: %s' % txt)


if __name__ == '__main__':
    main()
