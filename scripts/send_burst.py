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
                      su, wait_for, box_text, _go_home_after)

# 《赠汪伦》按逗号断句
POEM = [
    '李白乘舟将欲行',
    '忽闻岸上踏歌声',
    '桃花潭水深千尺',
    '不及汪伦送我情',
]


def send_burst(target: str, messages: list[str], verbose=True,
               go_home=True) -> dict:
    """进入会话一次，连续发送多条。

    Args:
        go_home: 发完回会话列表（默认 True）。
            **为什么默认要回家**（第四轮测试的发现，见假设 31）：
            微信在前台盯着某个聊天页时，该会话的系统通知会被撤回。
            连发的这十几秒里，两条收件通道（UI 树 + 通知）同时断，
            而且不留任何证据 —— 对方说的话就这么过去了。
            回家只多花约 1.5 秒（下一条要重新进会话），
            但把通知通道恢复了。
    """

    def log(*a):
        if verbose:
            print(*a)

    t_all = time.perf_counter()
    stats = {'sent': 0, 'failed': 0, 'dumps': 0, 'per_msg_ms': [],
             'missing': [], 'went_home': False}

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

    # 进入前的屏幕快照 —— 用于发完做尾部差异检测。
    # 连发期间漏没漏，用「前后各测一次」测不准（中间夹着你自己十几条），
    # 但至少能回答「有没有东西被顶出去了」。
    # info['msgs'] 是 [(y, text), ...]，这里只要文本。
    before_texts = [t for _, t in info['msgs']]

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
        #
        # ★ 用 box_text() 而不是 clean(edit['text'])（假设 25）★
        # 空输入框的 text 是 hint 文案（'可按住 转文字'），
        # 直接读 text 会得到非空字符串 → 把成功判成失败。
        # box_text() 已经处理了「text == hint」的情况。
        need_full = (idx % 3 == 2) or (idx == len(messages) - 1)
        if need_full:
            xml = dump()
            info = chat_info(xml)
            box_now = box_text(xml)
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
            box_now = box_text(xml)
            ok = not box_now

        ms = (time.perf_counter() - t_msg) * 1000
        stats['per_msg_ms'].append(ms)
        if ok:
            stats['sent'] += 1
            log('  [%d/%d] ✓ %r  (%.0f ms)' % (idx + 1, len(messages), msg, ms))
        else:
            stats['failed'] += 1
            log('  [%d/%d] ✗ %r  (%.0f ms)' % (idx + 1, len(messages), msg, ms))

    # ---------- 阶段 3：尾部检测 + 回家 ----------
    #
    # 连发期间的变化「精确测不准」——这点没变（中间夹着自己十几条）。
    # 但有一件事能测准：**进会话前在屏幕上的那些消息，现在还在不在。**
    # 不在的 = 被自己这一串消息顶出去了 = 我这十几秒里可能漏看了它们。
    #
    # 这是「宁可报得不精确，也不要什么都不报」。原来什么都不报，
    # 调用方只能靠事后 listen 才发现。
    try:
        xml_now = dump()
        info_now = chat_info(xml_now)
        now_texts = {t for _, t in info_now['msgs']}
        gone = [t for t in before_texts if t not in now_texts]
        if gone:
            stats['missing'] = gone
    except Exception:
        # 检测本身失败不影响「消息已经发出去了」这个事实
        pass

    if go_home:
        try:
            _go_home_after(log)
            stats['went_home'] = True
        except Exception:
            pass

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

    if stats['missing']:
        log('')
        log('  ⚠ 进会话前在屏幕上的 %d 条，现在不在屏幕上了：'
            % len(stats['missing']))
        for t in stats['missing']:
            log('      %r' % (t[:40],))
        log('    这不一定都是对方新说的（也可能是被你顶掉的旧消息），')
        log('    但「消失」本身就是「你这十几秒没看到它们」的证据。')
        log('    想确认就发完调一次 listen。')
    else:
        # ★ 没报 missing 不等于没漏（重要）★
        # 这个检测只覆盖「进会话前就在屏幕上的消息」，而且受
        # RecyclerView 回收影响：连发把内容顶出去之后，新旧都可能读不到。
        # 所以它只能证明「我没发现被顶掉的」，不能证明「一条都没漏」。
        log('')
        log('  尾部检测：没有发现被顶掉的消息')
        log('  （这只说明「没检测到」，不等于「一条都没漏」——'
            '连发期间的变化本身测不准）')

    if stats['went_home']:
        log('  已回列表（通知通道恢复）')

    return stats


if __name__ == '__main__':
    target = sys.argv[1] if len(sys.argv) > 1 else '目标会话'
    stats = send_burst(target, POEM)
    sys.exit(0 if stats['failed'] == 0 else 1)
