"""QQ 批量发送。

复用微信 burst 的核心思路：
  进入会话一次，之后每条只做「点输入框 → 清空 → 输入 → 点发送」，
  输入框和发送按钮坐标缓存，不再 dump 找。

QQ 的优势：
  1. send_btn 有稳定 id，坐标更可靠
  2. 聊天页有标题 371，身份可随时确认
  3. 节点更少，dump 更快（488ms vs 微信 646-906ms）
"""

from __future__ import annotations

import base64
import sys
import time

sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent))
sys.stdout.reconfigure(encoding='utf-8')

from qq.send_qq import (T, by_id, chat_info, classify, clean, click_row,
                        dump, ensure_awake, goto_list, ime_visible, nodes,
                        parse_list, su, wait_for)


def send_burst(target: str, messages: list[str], verbose=True) -> dict:
    """进入会话一次，连续发送多条。"""

    def log(*a):
        if verbose:
            print(*a)

    t_all = time.perf_counter()
    stats = {'sent': 0, 'failed': 0, 'per_msg_ms': [], 'total_ms': 0}

    if ensure_awake():
        log('  [wake] 屏幕原本休眠，已唤醒')

    # ---------- 阶段 1：进入目标会话（只做一次）----------
    log('=== 阶段 1：进入 %r ===' % target)
    xml = goto_list(verbose=verbose)

    if classify(xml) != 'qq_list':
        log('  ❌ 到不了会话列表')
        return stats

    rows = parse_list(xml)
    row = next((r for r in rows if r['name'] == target), None)
    if not row:
        log('  ❌ 列表里没有 %r，当前: %r' % (target, [r['name'] for r in rows]))
        return stats
    log('  ✓ 找到 %r 预览=%r' % (row['name'], row['preview']))

    if not click_row(xml, row):
        log('  ❌ 点击失败')
        return stats
    xml, _ = wait_for(lambda x: classify(x) == 'qq_chat',
                      timeout=3.0, wait_first=1.0)
    if classify(xml) != 'qq_chat':
        log('  ❌ 没进聊天页')
        return stats

    info = chat_info(xml)
    if not info['edit']:
        log('  ❌ 没有输入框')
        return stats

    # QQ 有标题，直接强确认
    if info['title'] and target not in info['title']:
        log('  ⚠ 标题 %r 不符，中止' % info['title'])
        return stats
    log('  ✓ 已进入会话（标题=%r）' % info['title'])

    # ---------- 阶段 2：缓存坐标，连续发送 ----------
    log('')
    log('=== 阶段 2：连续发送 %d 条 ===' % len(messages))

    ib = info['edit']['bounds']
    input_xy = ((ib[0] + ib[2]) // 2, (ib[1] + ib[3]) // 2)

    send_xy = None
    if info['send']:
        sb = info['send']['bounds']
        send_xy = ((sb[0] + sb[2]) // 2, (sb[1] + sb[3]) // 2)

    for idx, msg in enumerate(messages):
        t_msg = time.perf_counter()

        # 2.1 点输入框
        su(f'input tap {input_xy[0]} {input_xy[1]}')
        su('am broadcast -a ADB_CLEAR_TEXT')
        su(f'am broadcast -a ADB_INPUT_B64 --es msg '
           f'{base64.b64encode(msg.encode()).decode()}')

        # 2.2 等输入生效（短轮询，不做 dump）
        time.sleep(0.25)

        # 2.3 发送
        if send_xy is None:
            xml = dump()
            info2 = chat_info(xml)
            if info2['send']:
                sb = info2['send']['bounds']
                send_xy = ((sb[0] + sb[2]) // 2, (sb[1] + sb[3]) // 2)
                su(f'input tap {send_xy[0]} {send_xy[1]}')
            else:
                su('input keyevent 66')
        else:
            su(f'input tap {send_xy[0]} {send_xy[1]}')

        time.sleep(0.3)

        # 2.4 校验：每 3 条做完整校验，中间做轻量
        need_full = (idx % 3 == 2) or (idx == len(messages) - 1)

        xml = dump()
        info2 = chat_info(xml)
        box_now = clean(info2['edit']['text']) if info2['edit'] else ''

        if need_full:
            itop = (info2['input_top'] or 2248 * 7 // 8) - 40
            in_msg = [t for y, t in info2['msgs'] if msg in t and y < itop]
            ok = bool(in_msg) and not box_now
            # 刷新坐标（界面可能滚动）
            if info2['edit']:
                ib2 = info2['edit']['bounds']
                input_xy = ((ib2[0] + ib2[2]) // 2, (ib2[1] + ib2[3]) // 2)
            if info2['send']:
                sb2 = info2['send']['bounds']
                send_xy = ((sb2[0] + sb2[2]) // 2, (sb2[1] + sb2[3]) // 2)
        else:
            ok = not box_now

        ms = (time.perf_counter() - t_msg) * 1000
        stats['per_msg_ms'].append(ms)
        if ok:
            stats['sent'] += 1
            log('  [%d/%d] ✓ %r  (%.0f ms)' % (idx + 1, len(messages), msg, ms))
        else:
            stats['failed'] += 1
            log('  [%d/%d] ✗ %r  (%.0f ms)' % (idx + 1, len(messages), msg, ms))

    total = (time.perf_counter() - t_all) * 1000
    stats['total_ms'] = total
    log('')
    log('=== 完成 ===')
    log('  成功 %d / 失败 %d' % (stats['sent'], stats['failed']))
    log('  总耗时 %.0f ms' % total)
    if stats['per_msg_ms']:
        avg = sum(stats['per_msg_ms']) / len(stats['per_msg_ms'])
        log('  每条平均 %.0f ms' % avg)

    return stats


if __name__ == '__main__':
    target = sys.argv[1] if len(sys.argv) > 1 else '目标会话'
    msgs = sys.argv[2:] or ['测试一', '测试二', '测试三']
    st = send_burst(target, msgs)
    print()
    for k, v in T.items():
        print('  %-6s %6.0f ms (n=%d)' % (k, sum(v) / len(v), len(v)))
    sys.exit(0 if st['failed'] == 0 else 1)
