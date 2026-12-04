from pathlib import Path
"""时间戳方案 B：从 UI 树读聊天页的时间分隔符。

微信聊天页有：
  br1 = 时间分隔符（如 '下午5:14'、'8月19日 下午5:14'）
  brc = 发送者
  bkl = 消息内容

这三个节点在 UI 树里按 y 坐标排列，
可以按位置配对：时间分隔符之后的所有消息，都属于那个时间点。

优点：
  不需要 Frida
  用已经验证过的 dump 机制
  时间格式是微信渲染过的，人类可读

缺点：
  只有「时间分隔符」，不是每条消息的精确时间
  但配合上面的消息顺序，足以重建对话时序
"""

import json
import os
import re
import sys
import time

sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent.parent))
import _bootstrap  # noqa: F401  加了 scripts/ 和仓库根到 sys.path
sys.stdout.reconfigure(encoding='utf-8')

from send_v12 import (chat_info, classify, clean, dump, nodes, su,
                      wait_for)

TARGET = sys.argv[1] if len(sys.argv) > 1 else '目标会话'


def get_time_markers(xml):
    """从聊天页 XML 读时间分隔符 + 消息，按 y 排序。"""
    ns = nodes(xml)
    items = []

    for n in ns:
        rid = n['rid'].split('/')[-1] if n['rid'] else ''
        text = n['text'].strip()
        if not text:
            continue
        y = n['bounds'][1]

        if rid == 'br1':
            items.append({'kind': 'time', 'y': y, 'text': text})
        elif rid == 'brc':
            items.append({'kind': 'sender', 'y': y, 'text': text})
        elif rid == 'bkl':
            items.append({'kind': 'msg', 'y': y, 'text': text})

    items.sort(key=lambda x: x['y'])
    return items


def main():
    print('目标: %r' % TARGET)

    # 进聊天页
    print()
    print('=== 导航 ===')
    xml = dump()
    k = classify(xml)
    print('  当前: %s' % k)

    if k != 'wechat_chat':
        # 用 send_v12 的 goto_list
        import send_v12 as V
        xml = V.goto_list(verbose=True)
        if classify(xml) == 'wechat_list':
            lst = V.parse_list(xml)
            tgt = next((r for r in lst if r['name'] == TARGET), None)
            if tgt and V.click_row(xml, tgt):
                xml, ok = wait_for(lambda x: classify(x) == 'wechat_chat',
                                   timeout=3.0, wait_first=1.2)
                print('  进入: %s' % ok)

    if classify(xml) != 'wechat_chat':
        print('  ❌ 没进聊天页')
        return

    # ---------- 采集当前屏幕 ----------
    print()
    print('=== 采集当前屏幕 ===')
    items = get_time_markers(xml)
    print('  节点: %d 个' % len(items))
    for it in items:
        print('    [%s] y=%-5d %r' % (it['kind'][:6], it['y'], it['text'][:50]))

    # ---------- 滚屏采集 ----------
    print()
    print('=== 滚屏采集 ===')
    all_items = []
    seen = set()

    def absorb(items_list):
        added = 0
        for it in items_list:
            key = (it['kind'], it['text'])
            if key in seen:
                continue
            seen.add(key)
            all_items.append(it)
            added += 1
        return added

    absorb(items)

    for i in range(8):
        if classify(dump()) != 'wechat_chat':
            print('  离开聊天页，停止')
            break
        su('input swipe 540 1400 540 800 450')
        time.sleep(1.6)
        xml = dump()
        its = get_time_markers(xml)
        added = absorb(its)
        print('    下滚 %d：+%d 节点（累计 %d）'
              % (i + 1, added, len(all_items)))
        if added == 0:
            print('    无新增，停止')
            break

    # ---------- 重建对话时序 ----------
    print()
    print('=== 重建时序 ===')

    # 按 y 分组是没用的（滚屏后 y 会重复）
    # 改为：按采集顺序，时间分隔符作为「时间锚点」
    timeline = []
    cur_time = None

    for it in all_items:
        if it['kind'] == 'time':
            cur_time = it['text']
        elif it['kind'] == 'msg':
            timeline.append({
                'time_marker': cur_time,
                'content': it['text'],
            })
        elif it['kind'] == 'sender':
            # 发送者跟在消息后一行，记为上一个消息的发送者
            if timeline and not timeline[-1].get('sender'):
                timeline[-1]['sender'] = it['text']

    print('  消息节点: %d' % len(timeline))
    print()
    for i, t in enumerate(timeline[:40]):
        print('  [%2d] %-16s %-12s %r'
              % (i + 1, t.get('time_marker') or '-',
                 (t.get('sender') or '-')[:10],
                 t['content'][:45]))

    # 保存
    out = {
        'target': TARGET,
        'source': 'ui_tree',
        'count': len(timeline),
        'time_markers': sorted({t.get('time_marker') for t in timeline
                                if t.get('time_marker')}),
        'timeline': timeline,
    }
    out_path = str(Path(__file__).parent) + r'\ui_timeline.json'
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print()
    print('保存: %s' % out_path)
    print('时间锚点: %r' % out['time_markers'][:10])


if __name__ == '__main__':
    main()
