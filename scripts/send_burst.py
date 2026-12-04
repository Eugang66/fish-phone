"""连续发送多条消息，只走一次「进入会话」的流程。

需求：
  李白《赠汪伦》按逗号断句，一句一条，连续发送。
  重点验证：能不能不每条都走一遍完整流程。

流程设计：
  1. 回列表 → 确认群聊A → 进会话        （完整流程，1 次）
  2. 循环：输入一句 → 发送 → 校验      （每条只做这 3 步）
  3. 结束

关键优化：
  进会话后，输入框位置不会变，发送按钮位置也不会变。
  所以第 2 步可以缓存这两处的坐标，不再每轮都 dump 找。

  但要留有兜底：如果连续 N 条后校验失败，重新 dump 一次。

注意《赠汪伦》原文：
  李白乘舟将欲行，忽闻岸上踏歌声。
  桃花潭水深千尺，不及汪伦送我情。
"""

import base64
import re
import subprocess
import sys
import time

sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent))
sys.stdout.reconfigure(encoding='utf-8')

import uiautomator2 as u2

from send_v12 import (chat_info, classify, click_row, clean, dev, dump,
                      ensure_awake, ime_visible, nodes, parse_list, send,
                      su, wait_for)

# 《赠汪伦》按逗号断句
POEM = [
    '李白乘舟将欲行',
    '忽闻岸上踏歌声',
    '桃花潭水深千尺',
    '不及汪伦送我情',
]


def send_burst(target: str, messages: list[str], verbose=True) -> dict:
    """进入会话一次，连续发送多条。"""

    def log(*a):
        if verbose:
            print(*a)

    t_all = time.perf_counter()
    stats = {'sent': 0, 'failed': 0, 'dumps': 0, 'per_msg_ms': []}

    if ensure_awake():
        log('  [wake] 屏幕原本休眠，已唤醒')

    # ---------- 阶段 1：进入目标会话（完整流程，只做一次）----------
    log('=== 阶段 1：进入 %r ===' % target)
    xml = dump()
    k = classify(xml)
    log('  起点: %s' % k)

    if k == 'wechat_chat':
        # 在聊天页，但不知道是不是目标会话 → 回列表确认
        has_ime, _ = ime_visible(xml)
        if has_ime:
            su('input keyevent 4')
            xml, _ = wait_for(lambda x: not ime_visible(x)[0],
                              timeout=1.2, wait_first=0.45)
        su('input keyevent 4')
        xml, _ = wait_for(lambda x: classify(x) == 'wechat_list',
                          timeout=1.8, wait_first=0.35)
        k = classify(xml)
        log('  返回后: %s' % k)

    if k == 'not_wechat':
        su('am start -n com.tencent.mm/.ui.LauncherUI')
        xml, _ = wait_for(lambda x: classify(x) in ('wechat_list', 'wechat_chat'),
                          timeout=3.0, wait_first=1.5)
        k = classify(xml)
        if k == 'wechat_chat':
            su('input keyevent 4')
            xml, _ = wait_for(lambda x: classify(x) == 'wechat_list',
                              timeout=1.8, wait_first=0.35)
            k = classify(xml)
        log('  启动后: %s' % k)

    if k != 'wechat_list':
        log('  ❌ 到不了会话列表')
        return stats

    rows = parse_list(xml)
    row = next((r for r in rows if r['name'] == target), None)
    if not row:
        log('  ❌ 列表里没有 %r，当前: %r' % (target, [r['name'] for r in rows]))
        return stats
    log('  ✓ 找到 %r 预览=%r' % (row['name'], row['preview']))

    if not click_row(xml, row):
        log('  ❌ 无可点击容器')
        return stats
    xml, _ = wait_for(lambda x: classify(x) == 'wechat_chat',
                      timeout=2.5, wait_first=0.85)
    if classify(xml) != 'wechat_chat':
        log('  ❌ 没进聊天页')
        return stats

    info = chat_info(xml)
    if not info['edit']:
        log('  ❌ 没有输入框')
        return stats
    log('  ✓ 已进入会话，发送者 %r' % (info['senders'][-3:] or '(无)'))

    # ---------- 阶段 2：缓存坐标，连续发送 ----------
    log('')
    log('=== 阶段 2：连续发送 %d 条 ===' % len(messages))

    input_rect = info['edit']['bounds']
    input_cx = (input_rect[0] + input_rect[2]) // 2
    input_cy = (input_rect[1] + input_rect[3]) // 2

    # 发送按钮位置：先输入第一条，找到按钮后缓存
    send_btn_xy = None

    for idx, msg in enumerate(messages):
        t_msg = time.perf_counter()

        # 2.1 点输入框（坐标已缓存）
        su(f'input tap {input_cx} {input_cy}')
        su('am broadcast -a ADB_CLEAR_TEXT')
        su(f'am broadcast -a ADB_INPUT_B64 --es msg '
           f'{base64.b64encode(msg.encode()).decode()}')

        # 2.2 少量等待让 UI 反映输入
        time.sleep(0.2)

        # 2.3 发送：首次需要 dump 找按钮，之后用缓存坐标
        if send_btn_xy is None:
            xml = dump()
            btn = next((n for n in nodes(xml) if n['text'].strip() == '发送'), None)
            if btn:
                b = btn['bounds']
                send_btn_xy = ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)
                su(f'input tap {send_btn_xy[0]} {send_btn_xy[1]}')
            else:
                su('input keyevent 66')
        else:
            su(f'input tap {send_btn_xy[0]} {send_btn_xy[1]}')

        time.sleep(0.35)

        # 2.4 校验：每 3 条做一次完整校验，中间用轻量校验
        need_full = (idx % 3 == 2) or (idx == len(messages) - 1)
        if need_full:
            xml = dump()
            info = chat_info(xml)
            box_now = clean(info['edit']['text']) if info['edit'] else ''
            itop = (info['input_top'] or 2248 * 7 // 8) - 40
            in_msg = [t for y, t in info['msgs'] if msg in t and y < itop]
            ok = bool(in_msg) and not box_now
            # 顺带刷新输入框坐标（如果界面滚动过）
            if info['edit']:
                ir = info['edit']['bounds']
                input_cx = (ir[0] + ir[2]) // 2
                input_cy = (ir[1] + ir[3]) // 2
        else:
            # 轻量校验：只看输入框是否为空（用一次 dump 的代价换可靠性）
            xml = dump()
            info = chat_info(xml)
            box_now = clean(info['edit']['text']) if info['edit'] else ''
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
        log('  对比：单条完整流程约 5000-7000 ms')

    return stats


if __name__ == '__main__':
    target = sys.argv[1] if len(sys.argv) > 1 else '目标会话'
    stats = send_burst(target, POEM)
    sys.exit(0 if stats['failed'] == 0 else 1)
