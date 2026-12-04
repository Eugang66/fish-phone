from pathlib import Path
import os
"""完整验证 v12：制造「输入法开着」的状态，跑完整流程。

之前没测到的场景：
  起点 = 聊天页 + 输入法面板弹出
  
这个场景下 v12 应该：
  1. 检测到输入法 → 按返回收它（页面不变，不算失败）
  2. 再按返回 → 退到列表
  总共 2 次返回，2-3 次 dump

同时统计：每种起点下的 dump 次数和总耗时。
"""

import sys
import time

sys.path.insert(0, str(Path(__file__).parent))
sys.stdout.reconfigure(encoding='utf-8')

import send_v12 as V
from send_v12 import (classify, dump, ime_visible, nodes, send, su)


def ensure_chat(tap_input=False):
    """确保在目标会话聊天页。tap_input=True 时点开输入框让输入法弹出。"""
    xml = dump()
    k = classify(xml)
    if k == 'wechat_list':
        ns = nodes(xml)
        for n in ns:
            if n['text'].strip() == '目标会话':
                y = n['bounds'][1]
                cands = [m for m in ns if m['clickable']
                         and m['bounds'][1] <= y <= m['bounds'][3]
                         and (m['bounds'][2] - m['bounds'][0]) > 432]
                if cands:
                    cands.sort(key=lambda m: (m['bounds'][3] - m['bounds'][1]) *
                               (m['bounds'][2] - m['bounds'][0]))
                    b = cands[0]['bounds']
                    su(f'input tap {(b[0]+b[2])//2} {(b[1]+b[3])//2}')
                    time.sleep(1.2)
                    break
        xml = dump()
        k = classify(xml)

    if k != 'wechat_chat':
        return False, False

    if tap_input:
        edits = [n for n in nodes(xml) if 'EditText' in n['cls']]
        if edits:
            b = edits[0]['bounds']
            su(f'input tap {(b[0]+b[2])//2} {(b[1]+b[3])//2}')
            time.sleep(0.9)
            xml = dump()

    has_ime, marker = ime_visible(xml)
    return True, has_ime


def run_case(name, tap_input):
    print()
    print('=' * 60)
    print('场景: %s' % name)
    print('=' * 60)

    entered, has_ime = ensure_chat(tap_input=tap_input)
    if not entered:
        print('  ❌ 无法进入聊天页')
        return None

    print('  起点: 聊天页, 输入法%s' % ('开着' if has_ime else '关着'))

    # 清空计时
    V.T.clear()

    t0 = time.perf_counter()
    ok = send('目标会话', '验证%s' % ('A' if tap_input else 'B'), verbose=True)
    total = (time.perf_counter() - t0) * 1000

    dumps = V.T.get('dump', [])
    print()
    print('  dump 次数: %d, 总 dump 耗时: %.0f ms' % (len(dumps), sum(dumps)))
    print('  结果: %s, 总耗时 %.0f ms' % ('✅' if ok else '❌', total))

    return {'ok': ok, 'total_ms': total, 'dumps': len(dumps), 'has_ime': has_ime}



def main():
    print('=' * 60)
    print('v12 完整验证')
    print('=' * 60)

    results = []

    # 场景 1：输入法开着（之前没测到的关键场景）
    r1 = run_case('聊天页 + 输入法开着', tap_input=True)
    if r1:
        results.append(('输入法开着', r1))

    time.sleep(1.5)

    # 场景 2：输入法关着（对照）
    r2 = run_case('聊天页 + 输入法关着', tap_input=False)
    if r2:
        results.append(('输入法关着', r2))

    print()
    print('=' * 60)
    print('汇总')
    print('=' * 60)
    for name, r in results:
        print('  %-14s 结果=%s  dump=%d次  %.0f ms'
              % (name, '✅' if r['ok'] else '❌', r['dumps'], r['total_ms']))

    if len(results) == 2:
        a, b = results[0][1], results[1][1]
        print()
        print('  输入法开着 vs 关着 的差异: %.0f ms'
              % (a['total_ms'] - b['total_ms']))
        print('  dump 次数差异: %d 次' % (a['dumps'] - b['dumps']))


if __name__ == '__main__':
    main()
