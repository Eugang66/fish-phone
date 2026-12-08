#!/usr/bin/env python3
"""读：正常聆听 + 断层补拉。

属于「读」这一层。它不依赖发送 —— 鱼可以一直不说话，只读。

两个入口：
  listen(chat)        进会话读一次可视区，和上次比对，报告连续性
  catchup(chat)       发现断层时，滚上去追到上次读到的位置就停

补拉为什么能停：
  用重叠检测判断「滚到哪里和上次读到的接上了」。
  接上就停，不数条数 —— 因为可视区条数会浮动（4-9 条）。

为什么补完要回家：
  滚动会改变会话位置，回家再进来自动回到最新（实测）。
  顺带把「会话内通知被撤」的状态也恢复了。
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent))
sys.stdout.reconfigure(encoding='utf-8')

import send_v12 as V

STATE = Path(str(Path(__file__).parent) + r'\.listen_state.json')

# 滚动参数（实测出来的）
SCROLL_DISTANCE = 900       # 一次滚多远
SCROLL_DURATION = 300       # 滚多久
SCROLL_SETTLE = 0.25        # 滚完等多久再读

# 手指从上方划到下方 = 内容上移 = 看更早的消息
# 反过来（下划到上）是回底部。实测确认过。
SWIPE_TO_OLDER = 'input swipe 540 300 540 {end} 300'


# ---------------------------------------------------------------------------
# 读
# ---------------------------------------------------------------------------

# 头像节点的 resource-id 后缀（实测微信 8.0.80）
AVATAR_RID = 'bk1'
# 自己的消息气泡右边界（实测 924），对方的在 156-912 之间
# 注意：对方的长消息也能到 912，所以不能只靠右边界判断
SELF_RIGHT_EDGE = 920
# 头像在左还是右，是判断「谁发的」最可靠的依据
SELF_AVATAR_X = 900


def _avatars(xml):
    """抓出所有头像节点：[(y中心, 昵称, 是否在右)]。

    为什么用头像而不是别的：
        - 气泡左右边界不可靠：对方的长消息也能到 x2=912，
          和我的 924 只差 12px，用 900 当阈值必然误判
        - brc（发送者名）位置不稳：有时在上、有时在下，还会被滚出屏幕
        - 头像节点的 content-desc 是「<昵称>头像」，而且左右位置固定

    实测：群里两人故意换昵称说「我是联系人B」，按头像仍分得清。
    """
    out = []
    for n in V.nodes(xml):
        if n['rid'].split('/')[-1] != AVATAR_RID:
            continue
        desc = n.get('desc') or ''
        if not desc.endswith('头像'):
            continue
        b = n['bounds']
        out.append({
            'y': (b[1] + b[3]) // 2,
            'name': desc[:-2],              # 去掉「头像」两个字
            'right': b[0] >= SELF_AVATAR_X,
            'top': b[1],
            'bottom': b[3],
        })
    return out


def read_visible(xml=None):
    """读当前会话可视区的消息，按 y 从上到下。

    每条消息带上发言人和归属：
        mine      是不是我发的（按头像左右判断）
        who       发言人昵称；我自己发的固定为「我」
        speakers  本屏出现过的人（去重，按首次出现顺序）

    怎么判断谁发的（实测调出来的）：
        每个气泡旁边有一个头像节点（rid 结尾 bk1，content-desc 是「X头像」）。
        找和气泡纵向重叠最多的头像，那个头像就是这条消息的主人。
        右边界 >= 900 的头像是我的。
    """
    if xml is None:
        xml = V.dump()

    heads = _avatars(xml)

    msgs = []
    for n in V.nodes(xml):
        if n['rid'].split('/')[-1] != 'bkl' or not n['text'].strip():
            continue

        y1, y2 = n['bounds'][1], n['bounds'][3]
        mine = None
        who = None

        if heads:
            # 找纵向重叠最多的头像
            best = None
            best_ov = 0
            for h in heads:
                ov = min(y2, h['bottom']) - max(y1, h['top'])
                if ov > best_ov:
                    best_ov = ov
                    best = h
            if best is None:
                # 没有重叠：取纵向最近的
                best = min(heads, key=lambda h: abs(h['y'] - (y1 + y2) // 2))
            mine = best['right']
            who = '我' if mine else best['name']
        else:
            # 没有头像（单聊页面两侧都不显示头像）→ 只能靠气泡右边界粗判
            mine = n['bounds'][2] >= SELF_RIGHT_EDGE
            who = '我' if mine else None

        msgs.append({
            'text': n['text'],
            'y': y1,
            'mine': mine,
            'who': who,
        })

    msgs.sort(key=lambda m: m['y'])
    return msgs


def enter_chat(name):
    """从列表进指定会话。

    ★ 守卫和判断必须用同一次 dump（第六轮 OPT-01，3/3 稳定复现）★

    原来的写法是两次独立的 dump：

        if V.classify(V.dump()) != 'wechat_list':   # 守卫：要不要兜底
            V.goto_list(...)
        xml = V.dump()                              # 判断：能不能用
        if V.classify(xml) != 'wechat_list':
            return False

    第六轮实测：通知把微信唤起来、正从列表页往公众号页切的时候，
    第 1 次 dump 拍到**旧画面**（wechat_list）→ 守卫认为「已经在列表，
    不用回列表」→ 跳过兜底；第 2 次 dump 拍到**新画面**（wechat_other）
    → 判定失败 → 报「进不去会话」。两次 dump 只差约 80ms，页面已经换了。

    后果特别坏：报错说「微信不在前台 / 会话名不对 / 需要往下翻」，
    而真实情况是微信确实在前台、只是停在公众号页、正在切页。
    **报错指向完全错误的方向，比直接崩溃更费时间。**

    修法（测试者建议的最小改动）：只 dump 一次，守卫看到什么就用什么。
    两次 dump 之间的页面变化是竞态的唯一来源，合并之后这个窗口就不存在了。
    顺带把 goto_list 的返回值用起来 —— 它本来就返回 xml，
    原来那次 dump 是白花的。

    这对应本项目反复记录的那条纪律：
    **不要用「一个会变的量」去判断「一个不该变的性质」。**
    （对照 inner/案例/被证伪的假设.md 里 BUG-01 的教训：
      「只校验 cur 的 y，不校验 prev」—— 同一个病。）
    """
    xml = V.dump()
    if V.classify(xml) != 'wechat_list':
        # goto_list 自己返回 xml，别再 dump 第二次
        try:
            xml = V.goto_list(verbose=False)
        except Exception:
            xml = V.dump()
        if not xml or V.classify(xml) != 'wechat_list':
            # 真的回不去才放弃。这里把「为什么回不去」说清楚，
            # 免得调用方照着「会话名不对」的方向白查。
            return False

    rows = V.parse_list(xml)
    row = next((r for r in rows if r['name'] == name), None)
    if not row:
        return False

    V.click_row(xml, row)
    V.wait_for(lambda x: V.classify(x) == 'wechat_chat',
               timeout=2.5, wait_first=0.9)
    return V.classify(V.dump()) == 'wechat_chat'


def go_home():
    """回微信会话列表。回家后重进会话会回到最新位置（实测）。

    ★ 语义边界（第五轮测试纠正过 AI 三次的地方）★
    「回家」= 微信回到**自己的会话列表页**（com.tencent.mm/.ui.LauncherUI）。
    它**不等于**「微信退到后台」：

      · 微信在前台 → 该会话的通知会被系统撤回（这是本项目选择
        「读/发完必须回列表」的根本原因 —— 回列表 = 恢复通知通道）。
      · 微信退到桌面后台 → 通知才完全正常。

    所以 go_home() 只保证「不在聊天页」，不保证「微信在后台」。
    如果之后想完全恢复通知，需要再按一次 HOME 让微信退到后台。
    第五轮最后留下的未解问题：go_home() 后微信仍在前台，
    通知通道是否真的恢复 —— 见 inner/案例/test-reports/TEST_ROUND5（fg_vs_bg 实验）。
    """
    if V.classify(V.dump()) == 'wechat_list':
        return True
    for _ in range(2):
        V.su('input keyevent 4')
        time.sleep(0.22)
        if V.classify(V.dump()) == 'wechat_list':
            return True
    return False


def unread_count(name):
    """读某个会话的未读数。没有就返回 None。

    注意：o_u 只在「进会话之前」有意义。进过会话就归零了。
    """
    if V.classify(V.dump()) != 'wechat_list':
        return None

    xml = V.dump()
    ns = V.nodes(xml)
    for n in ns:
        if n['rid'].split('/')[-1] != 'kbq' or n['text'].strip() != name:
            continue
        y = n['bounds'][1]
        for m in ns:
            if (m['rid'].split('/')[-1] == 'o_u'
                    and abs(m['bounds'][1] - (y - 17)) < 25):
                return m['text'].strip()
        return None
    return None


# ---------------------------------------------------------------------------
# 状态
# ---------------------------------------------------------------------------

def load_state():
    try:
        return json.loads(STATE.read_text('utf-8'))
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state):
    try:
        STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                         encoding='utf-8')
    except OSError:
        pass


def get_prev(name):
    """取上次读到的消息。"""
    return load_state().get(name, {}).get('messages', [])


def put_state(name, messages, o_u=None):
    state = load_state()
    state[name] = {
        'messages': messages[-60:],
        'at': int(time.time() * 1000),
        'o_u': o_u,
        'lastText': messages[-1]['text'] if messages else None,
    }
    save_state(state)


# ---------------------------------------------------------------------------
# 聆听
# ---------------------------------------------------------------------------

def listen(name, verbose=True):
    """进会话读一次，和上次比对。

    返回:
      gap_level  'none' 连续 / 'first' 首次 / 'self' 自己动作导致 / 'real' 真断层
      gap        gap_level != 'none'
    """
    import overlap as OV

    base_o_u = unread_count(name)   # 进会话前读，进来就没了

    if not enter_chat(name):
        if verbose:
            print(f'❌ 进不去会话 {name!r}')
            print()
            print('   可能的原因：')
            print('     · 会话名不对（要和微信列表里完全一致，含空格和表情）')
            print('     · 微信不在前台')
            print('     · 屏幕上没有这个会话（需要往下翻）')
            # 顺手报一下当前有哪些会话，省得再跑一次
            try:
                if V.classify(V.dump()) == 'wechat_list':
                    rows = V.parse_list(V.dump())
                    names = [r['name'] for r in rows]
                    print()
                    print(f'   当前列表里有: {names}')
            except Exception:
                pass
        return {'chat': name, 'error': '进不去会话'}

    cur = read_visible()
    if not cur:
        if verbose:
            print(f'❌ {name!r} 读不到消息')
            print()
            print('   可能的原因：')
            print('     · 这类会话没有消息节点（如「公众号」）')
            print('     · 会话是空的')
        go_home()
        return {'chat': name, 'error': '读不到消息', 'count': 0}

    prev = get_prev(name)
    k, direction, offset = OV.find_overlap(prev, cur)

    if not prev:
        gap, reason = 'first', '首次读取，没有可比对象'
    elif k > 0:
        gap, reason = 'none', '和上次接得上'
    else:
        # 接不上，区分「自己动作导致上推」和「真的漏了」
        last_prev = prev[-1]['text']
        if any(m['text'] == last_prev for m in cur):
            gap, reason = 'self', '上次最后一条仍在可视区'
        else:
            gap, reason = 'real', '上次最后一条已不在可视区'

    merged = OV.merge(prev, cur, k, direction, offset)
    put_state(name, merged, base_o_u)

    # 本屏出现过的人（去重，按首次出现顺序）
    speakers = []
    for m in cur:
        w = m.get('who')
        if w and w not in speakers:
            speakers.append(w)

    result = {
        'chat': name,
        'count': len(cur),
        'overlap': k,
        'direction': direction,
        'offset': offset,
        'gap': gap != 'none',
        'gap_level': gap,
        'gap_reason': reason,
        'messages': [m['text'] for m in cur],
        # 谁说的 —— 群聊里这比内容本身还重要
        'who': [m.get('who') for m in cur],
        'mine': [m.get('mine') for m in cur],
        'speakers': speakers,
        'merged_count': len(merged),
        'baseline_o_u': base_o_u,
    }

    if verbose:
        print(f'=== {name} ===')
        print(f'  读到 {len(cur)} 条:')
        for m in cur:
            w = m.get('who')
            tag = f'{w}: ' if w else ''
            print(f'    {tag}{m["text"][:52]!r}')
        print()
        if speakers:
            print(f'  本屏出现: {", ".join(speakers)}')
        print(f'  进会话前 o_u: {base_o_u or "（无未读）"}')

        if gap == 'first':
            print('  重叠: — （首次读取）')
        elif gap == 'none':
            shift = f'（错位 {offset} 条）' if offset else ''
            print(f'  重叠: {k} 条（{direction}）{shift} ✅ 连续')
            print(f'        合并后共 {len(merged)} 条')
        elif gap == 'self':
            print('  重叠: 0  ⚠ 可能只是自己动作导致的位移')
            print('        （上次最后一条仍在可视区，不用补）')
        else:  # real
            print('  重叠: 0  ❌ 真断层')
            print('        ' + reason)
            print()
            print('        → 调用 catchup() 补：')
            print(f"          listen.catchup('{name}')")

        if base_o_u:
            try:
                un = int(base_o_u)
                if un > len(cur):
                    print(f'  ⚠ o_u 说欠 {un} 条，只读到 {len(cur)} 条')
                else:
                    print(f'  ✓ o_u({un}) ≤ 读到的({len(cur)})')
            except ValueError:
                pass

        print()

    # ★ 读完必须回家（第五轮 P0-1，全项目最隐蔽的坑）★
    #
    # 微信在前台盯着某个聊天页时，**这个会话的通知会被系统撤回**。
    # 换句话说：不进会话 = 通知通道活着；一进会话 = 通道悄悄死了。
    # 所以「读完了」不只是完成一次 UI 操作 —— 它同时决定了
    # 通知通道（唯一不用轮询的叫醒方式）还活不活着。
    #
    # 不回列表 = 悄悄关掉自己的通知通道，之后 watch.py 永远安静。
    # 你以为「世界很安静」，其实只是「没人叫你」——这正是本项目
    # 反复警告的「看起来成功」。
    #
    # 这条规则曾经只写在 AGENTS.md 里（靠 AI 自觉的纪律），但纪律
    # 靠不住：第五轮之前每次读都停在聊天页，前几轮的测试 AI 太聪明，
    # 自己会补一个回家动作，把这个缺陷掩盖了。第一轮遇到照文档执行、
    # 不自己发挥的 AI，缺陷立刻现形。
    #
    # 所以现在把它做成 listen 自己的行为（不是纪律，是代码）：
    # 无论读成读败，结束前无条件回到列表。AI 不需要记得这条规则，
    # 也不需要决定「要不要回家」——没有选择，代码替它做。
    go_home()
    if verbose:
        print()
        print('  ✓ 已回会话列表（不在聊天页了）')
        print('    （微信在前台盯着聊天页时，该会话的通知会被撤回；')
        print('      回列表 = 至少不在聊天页。注意微信仍在**前台**，')
        print('      通知通道是否完全恢复需实测 —— 见本轮 fg_vs_bg 实验。）')

    return result


def gap_level_label(gap):
    return {
        'first': '首次读取',
        'self': '可能只是自己动作',
        'real': '真断层',
    }.get(gap, gap)


# ---------------------------------------------------------------------------
# 补拉
# ---------------------------------------------------------------------------

def catchup(name, stop_at=None, max_rounds=8, verbose=True, forward=None):
    """向上滚动补读更早的消息。

    纯读功能，不需要发消息。鱼一直不说话时也能用。

    Args:
        stop_at: 出现其中任意一条文本就停。
                 通常来自 send() 的返回值 info['missing']。
                 None 表示滚满 max_rounds 次。

        forward: 合并方向。True = 追新的（正向追加），False = 补旧的。
                 None（默认）= 自动判断。
                 **把 send 的 missing 传进来时建议显式 forward=True**，
                 因为 missing 是「发送期间被顶出去的」，一定比状态尾部新。

        max_rounds: 最多滚几次。每次约 1.2 秒，补 4-5 条。

    锚点怎么定的（这里踩过一个坑）：
        原来用「状态里最新的那条」当锚点 —— 但回家重进会自动回到最新屏幕，
        那条永远就在屏幕上，所以永远第一轮就停，rounds 恒为 0。

        正确的锚点应该是「当前屏幕最旧的那条」：
        要往前延伸，起点是当前能看到的最早一条，
        滚上去之后，只有当「新看到的内容」覆盖了它，才算接上了。

    停止条件（任一满足）:
        1. stop_at 里任意一条出现（调用方给的明确目标）
        2. 连续两次滚不出新内容（到顶了）
        3. 滚了 max_rounds 次

    返回:
        caught      补到几条
        rounds      滚了几次
        connected   是否命中 stop_at
        messages    补到的内容（从新到旧）
    """
    import overlap as OV

    base_o_u = unread_count(name)

    if not enter_chat(name):
        if verbose:
            print(f'❌ 进不去会话 {name!r}')
            print()
            print('   可能的原因：')
            print('     · 会话名不对（要和微信列表里完全一致，含空格和表情）')
            print('     · 微信不在前台')
            print('     · 屏幕上没有这个会话（需要往下翻）')
            # 顺手报一下当前有哪些会话，省得再跑一次
            try:
                if V.classify(V.dump()) == 'wechat_list':
                    rows = V.parse_list(V.dump())
                    names = [r['name'] for r in rows]
                    print()
                    print(f'   当前列表里有: {names}')
            except Exception:
                pass
        return {'chat': name, 'error': '进不去会话'}

    prev = get_prev(name)

    # 要等的锚点集合：只用调用方给的。没给就纯滚次数。
    anchors = set(stop_at or [])

    # ★ 没有基线就别滚了（第六轮 BUG-05）★
    #
    # 第六轮实测：临时移走 .listen_state.json 后跑 catchup，
    # 脚本在正文里明确打了「没有基线……不要再空滚」，
    # 然后**还是滚了 4 次**（4.6 秒、多次 dump），最后报 RESULT=OK。
    #
    # 「既然必然接不上，就没必要真去滚」—— 这句话原来只写在注释里。
    # 现在把它变成行为：没有 prev 且调用方也没给锚点时，直接结束。
    #
    # 为什么保留「有锚点」的例外：
    #   如果给了 --stop-at，虽然没基线，但至少可以试着找那条消息的原文
    #   （有些调用方只想要那一条的可见文本，不关心接不接得上）。
    #   这种情况下滚是有意义的，不拦。
    if not prev and not anchors:
        if verbose:
            print(f'❌ 没有基线，catchup 无法工作')
            print()
            print('   原因：catchup 是「从上次读到的地方往回找」，')
            print('         状态里没有这个会话 = 没有起点，滚多少次都接不上。')
            print()
            print('   正确动作（二选一）：')
            print(f'     A. 建基线（推荐，一次就够）：')
            print(f'          python scripts/wechat_read/hook_final.py {name}')
            print(f'          python scripts/history.py --import --chat {name}')
            print()
            print('     B. 只是想要某条消息的原文 → 给锚点，允许没基线：')
            print(f'          python scripts/listen.py catchup {name} --stop-at "那句话"')
            print()
            print('   （这次没有滚任何一轮 —— 空滚只是浪费时间，还会打乱屏幕。）')
        return {'chat': name, 'error': '没有基线（先建基线，或给 --stop-at）',
                'caught': 0, 'rounds': 0, 'connected': False, 'messages': []}

    # ★ 方向判定（第四轮测试发现的 bug，见假设 30）★
    #
    # merge_scrolled_back 的契约是「chronological 比 prev 更旧」，
    # 它是给「向上滚补历史」写的。但 send() 的 missing 恰恰相反 ——
    # 那是发送前就在屏幕上的消息，比 prev 尾部**更新**。
    #
    # 把更新的内容喂给「更旧」的分支 → 走 _prepend_new() →
    # 最新消息被插到状态最前面，尾部退回旧消息 →
    # 下一次 listen 必然 gap=real → 又提示 catchup → 脏状态自我繁殖。
    #
    # 判据用「锚点在 prev 尾部的位置」，而不是「在不在 prev 里」：
    #   · send 的 missing 是从屏幕抓的，很可能**已经在 prev 里**了
    #     （只是不在尾部），所以「不在 prev 里」这个判据会漏判。
    #   · 真正要问的是：锚点是不是 prev 尾部**之后**的东西？
    #     是 → 正向追加；否 → 老路（向上滚补历史）。
    #
    # 怎么算「之后」：看锚点在 prev 里的位置。
    #   · 锚点一个都不在 prev 里           → 比 prev 新，正向追加
    #   · 锚点在 prev 里，且最靠后那次
    #     也不在最后 3 条内                 → prev 之后又过了一段，正向追加
    #   · 锚点就在 prev 尾部             → 是「接着上次读」，走老路
    prev_texts = {m['text'] for m in prev}
    if forward is not None:
        # 调用方明确说了方向，以它为准
        forward_mode = bool(forward) and bool(prev)
    elif anchors and prev:
        pos = [i for i, m in enumerate(prev) if m['text'] in anchors]
        if not pos:
            forward_mode = True
        else:
            # max(pos) 是锚点在 prev 里最靠后的位置
            forward_mode = max(pos) < len(prev) - 3
    else:
        # ★ 无锚点分支（第五轮 P0-2：这里以前没有 else）★
        #
        # 第五轮的坑：NEXT=catchup 群聊A（gap=real 时 listen 自动打印的）
        # 没有 --stop-at（stop_at=None → anchors 空），forward 也没传。
        # 于是 forward_mode **从头到尾没被赋值**，到下面
        # `if forward_mode:` 直接 UnboundLocalError —— 整个脚本崩。
        # 这是全仓库唯一一处「照文档操作必崩」的地方（测试者原话）。
        #
        # 修复：无锚点时走老路（向上滚补历史，forward_mode=False），
        # 绝不崩；同时把「两种没锚点」说清楚，引导 AI 下一步：
        #
        #   · prev 为空（没有基线）→ 不建基线的 catchup 必然 connected=false，
        #     再怎么滚都接不上。正确动作是建基线，不是重试。
        #   · prev 有但没传 --stop-at → 滚满 max_rounds 次，把能看到的
        #     旧消息全收进来；想精确停在某条，就传 --stop-at。
        forward_mode = False
        if verbose:
            if not prev:
                print('⚠ 没有基线（.listen_state.json 里没有这个会话）', flush=True)
                print('   catchup 是「从上次读到的地方往回找」，没有起点就永远接不上。', flush=True)
                print('   正确动作：先 python scripts/history.py --import --chat '
                      f'{name!r} 建基线，再回来 catchup；不要再空滚。', flush=True)
            else:
                print(f'⚠ 没有给锚点（--stop-at 为空），按老路向上滚 {max_rounds} 次', flush=True)
                print('   会把能看到的旧消息都收进来。', flush=True)
                print('   如果目标是「找到某条漏掉的消息」，加 --stop-at 精确停：', flush=True)
                print('     python scripts/listen.py catchup '
                      f'{name!r} --stop-at "漏掉的那句"', flush=True)
            print(flush=True)

    harvested = []          # 累积（最新在前，因为我们往上滚）
    harvested_fps = set()
    seen_texts = set()
    rounds = 0
    connected = False
    hit = None
    stalled = 0
    screen_oldest = None    # 首屏最旧的那条，滚上去后要越过它才算延伸

    t0 = time.perf_counter()

    # ★ forward_mode 的读法完全不同（第四轮测试的教训，见假设 30）★
    #
    # 向上滚 SWIPE_TO_OLDER 拿到的一定是**更旧**的内容 —— 这是 catchup 的
    # 本意，但对 send 的 missing 是错的：missing 是「发送期间被顶出去」的，
    # 它就在**当前屏幕的最新位置**上。
    #
    # 所以 forward_mode 不滚，只读首屏（进会话后已经在最新处），
    # 然后正向追加到状态尾部。滚了反而会把更旧的内容算进来。
    if forward_mode:
        cur = read_visible()          # 已经是「旧 → 新」（按 y 从上到下）
        if cur:
            harvested = list(cur)
            seen_texts = {m['text'] for m in cur}
            hit = next((t for t in anchors if t in seen_texts), None)
            connected = hit is not None
            screen_oldest = cur[0]['text']
        elapsed = (time.perf_counter() - t0) * 1000
        go_home()
        merged = list(prev)
        if harvested:
            # 首屏本来就是旧→新，直接正向追加，不要再 reversed。
            # （向上滚的 catchup 才需要 reversed：它累积时是最新在前。）
            merged = OV.merge_by_overlap(prev, harvested)[0]
            put_state(name, merged, base_o_u)

        miss = [t for t in (stop_at or []) if t not in seen_texts]
        if verbose:
            print(f'=== catchup {name}（正向）===')
            print(f'  读了 1 屏，{elapsed:.0f}ms（不滚动 —— '
                  f'要追的消息在最新位置）')
            print(f'  读到 {len(harvested)} 条')
            if anchors:
                if connected:
                    print(f'  命中锚点: ✅ {hit[:42]!r}')
                else:
                    print('  命中锚点: ❌ 不在这一屏'
                          '（可能已经被顶出一屏以上）')
            if harvested:
                print(f'  状态: {len(prev)} → {len(merged)} 条')
                print(f'  尾部: {merged[-1]["text"][:42]!r}')
        return {
            'chat': name, 'caught': len(harvested), 'rounds': 0,
            'connected': connected, 'hit': hit,
            'messages': list(harvested),
            'merged': len(merged), 'forward': True,
        }

    while rounds < max_rounds:
        cur = read_visible()
        if not cur:
            break

        if screen_oldest is None:
            # 首屏：记住最旧那条，作为「延伸起点」
            screen_oldest = cur[0]['text']

        batch_fps = OV.fingerprint(cur)
        added = 0
        for m, fp in zip(cur, batch_fps):
            if fp not in harvested_fps:
                harvested_fps.add(fp)
                harvested.append(m)
                added += 1
            seen_texts.add(m['text'])

        # 命中调用方给的锚点就停
        if anchors:
            found = [t for t in anchors if t in seen_texts]
            if found:
                connected = True
                hit = found[0]
                break

        # 没新内容 → 到头了
        if added == 0:
            stalled += 1
            if stalled >= 2:
                break
        else:
            stalled = 0

        # 往上滚（手指从上往下划 = 看更早）
        V.su(SWIPE_TO_OLDER.format(end=300 + SCROLL_DISTANCE))
        time.sleep(SCROLL_SETTLE)
        rounds += 1

    elapsed = (time.perf_counter() - t0) * 1000

    # 回家：回到列表（不在聊天页了；微信仍在前台，见 go_home 的语义边界）
    go_home()

    # 把补到的内容写回状态
    if harvested:
        chronological = list(reversed(harvested))

        if forward_mode:
            # 正向追加：锚点比 prev 更新，读到的这一屏是「prev 之后发生的事」。
            # merge_by_overlap 返回 (序列, 重叠数, 方向, 错位)，
            # 接不上时它会退化成「并集 + 指纹去重」，正好是我们要的。
            merged = OV.merge_by_overlap(prev, chronological)[0]
        else:
            merged = OV.merge_scrolled_back(prev, chronological)

        # 写入前自检：新状态不能超过「旧状态 + 本次补到的」。
        # 这是「有点脏就报警，别静默写」——前两次修复都是因为没这个自检，
        # 一个膨胀到 18 条、一个缩到 3 条，都要靠人发现。
        limit = len(prev) + len(harvested)
        if len(merged) > limit:
            if verbose:
                print()
                print(f'⚠ 状态异常：合并后 {len(merged)} 条，'
                      f'上限是 {limit} 条')
                print(f'  旧状态 {len(prev)} + 本次补到 {len(harvested)}')
                print('  已改用保守合并（只追加差集），并保留原状态')
            merged = list(prev) + [
                m for m in chronological
                if m['text'] not in {x['text'] for x in prev}
            ]

        # ★ 尾部方向自检 ★
        # 状态数组的末端必须是「最新」的那条，因为 gap 判定只看尾部。
        # 如果在追更新的消息，尾部却不含任何锚点/新内容，说明方向又反了。
        if forward_mode and merged:
            tail_texts = {m['text'] for m in merged[-3:]}
            fresh = {m['text'] for m in chronological} - prev_texts
            if fresh and not (tail_texts & fresh):
                if verbose:
                    print()
                    print('⚠ 合并方向可疑：状态尾部没有本次读到的新内容')
                    print(f'  尾部: {[m["text"][:20] for m in merged[-3:]]}')
                    print('  这说明「更新的消息」又被插到前面了 —— '
                          '先别信这份状态')
                    print('  可以跑 listen.py read 正向追一次修复')
        put_state(name, merged, base_o_u)

    miss = [t for t in (stop_at or []) if t not in seen_texts]

    if verbose:
        print(f'=== catchup {name} ===')
        print(f'  滚了 {rounds} 次，{elapsed:.0f}ms')
        print(f'  补到 {len(harvested)} 条')
        if screen_oldest:
            print(f'  延伸起点（首屏最旧）: {screen_oldest[:42]!r}')
        if anchors:
            if connected:
                print(f'  命中锚点: ✅ {hit[:42]!r}')
            else:
                print(f'  命中锚点: ❌ 滚了 {rounds} 次没找到')
        if stop_at:
            print(f'  要找的 {len(stop_at)} 条里，补到 '
                  f'{len(stop_at) - len(miss)} 条')
            for t in miss:
                print(f'    ⚠ 没找到: {t[:42]!r}')
        if harvested:
            print(f'  最早补到: {harvested[-1]["text"][:44]!r}')
        print()

    return {
        'chat': name,
        'caught': len(harvested),
        'rounds': rounds,
        'connected': connected,
        'hit': hit,
        'elapsed_ms': elapsed,
        'messages': [m['text'] for m in harvested],
        'missing': miss,
        'baseline_o_u': base_o_u,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

SUBCOMMANDS = ('listen', 'read', 'catchup')


def _usage_hint(cmd):
    """给一句「你是不是想用 X」，但**不改变行为**。

    历史（重要）：
        我最初用编辑距离判断「这个字符串像不像拼错的子命令」，
        距离 ≤2 就拒绝。结果是真实的英文会话名被大量误判：
            Team / Road / Read / reed / Lead / Feed / Bread / Near / Deal
        全部被当成拼错的 'read'，直接 return 1。
        旧用法 listen.py Team 本来能读到 Team，修完反而读不到了。

        这是「用一个更大的问题换掉一个较小问题」的典型。

    现在的做法：
        不猜。一律当会话名处理（先信用户）。
        如果会话不存在，listen() 会打印当前有哪些会话，
        用户自己看到 'readd' 和列表里的 'read' 就对上了。
        这里只额外补一句提示，不拦截。
    """
    low = cmd.lower()
    for sub in SUBCOMMANDS:
        # 只做「几乎完全相同」的判断，而且只用于提示
        if low == sub or (len(cmd) <= 8 and low.startswith(sub[:3])
                          and abs(len(cmd) - len(sub)) <= 1):
            return sub
    return None


def main():
    """CLI 入口。

    退出码语义（给 AI 看的，比输出文本更重要）：
        0   成功（读到了消息 / 补拉完成）
        1   用法错误（没有参数、缺会话名）—— 改命令
        2   运行失败（进不去会话、读不到消息）—— 查环境、查会话名

    「子命令拼错」为什么不返回 1：
        因为分不清「拼错的子命令」和「英文会话名」。
        宁可当会话名试一次 —— 试失败了会说「会话不存在，当前有这些」，
        用户自己就反应过来了。这比误拒真实会话名安全。
    """
    if len(sys.argv) < 2:
        print(__doc__)
        return 1

    cmd = sys.argv[1]

    if cmd in ('listen', 'read'):
        if len(sys.argv) < 3:
            print()
            print('❌ 缺会话名')
            print()
            print('   用法: python scripts/listen.py read <会话名>')
            print('   会话名要和微信列表里完全一致。')
            return 1
        r = listen(sys.argv[2])
        if 'error' in r:
            return 2

        # ---- 机器可读的结论 + 下一步（F-2）----
        #
        # 为什么代码里要说，而不是只写文档：
        #   用户只会说「帮我装这个」，AI 不会去读 docs 才知道该干什么。
        #   该做的判断必须出现在它的输出里。
        if r.get('gap_level') == 'real':
            print()
            print('RESULT=OK gap=real')
            print(f'NEXT=catchup {sys.argv[2]}')
            print('# 真断层：上次读到的最后一条已不在可视区，中间可能漏了。')
            print('# 不补也行 —— 补不补取决于那几条重不重要。')
        else:
            print()
            print(f'RESULT=OK gap={r.get("gap_level", "none")}')
            print('NEXT=none')

        # 读到了消息，但可能报 gap —— 那不是失败，是信息
        return 0

    if cmd == 'catchup':
        if len(sys.argv) < 3:
            print()
            print('❌ 缺会话名')
            print()
            print('   用法: python scripts/listen.py catchup <会话名> [选项]')
            print()
            print('   选项：')
            print('     --stop-at <文本>   滚到出现这段文本就停（可以给多个）')
            print('     --max-rounds N     最多滚几次（默认 8）')
            print('     --forward          追更新的消息（send 的 missing 一律加这个）')
            print()
            print('   不给 --stop-at 就是「无锚点，滚满 N 轮」。')
            print('   那是最难的一条路径 —— 只在「随便往前翻翻」时用。')
            print()
            print('   ★ --forward 很重要：状态数组的末端必须是「最新」的那条，')
            print('     因为 gap 判定只看尾部。追更新的消息却不加这个参数，')
            print('     最新消息会被插到状态最前面，尾部反而退回旧消息，')
            print('     于是下一次 listen 又报 gap=real —— 脏状态自我繁殖。')
            return 1

        name = sys.argv[2]
        rest = sys.argv[3:]

        # --stop-at 支持多个值，一直到下一个 -- 开头的参数为止
        stop_at = []
        max_rounds = 8
        forward = None
        i = 0
        while i < len(rest):
            a = rest[i]
            if a == '--stop-at':
                i += 1
                while i < len(rest) and not rest[i].startswith('--'):
                    stop_at.append(rest[i])
                    i += 1
                continue
            if a == '--forward':
                forward = True
                i += 1
                continue
            if a == '--max-rounds':
                i += 1
                if i < len(rest):
                    try:
                        max_rounds = int(rest[i])
                    except ValueError:
                        print(f'❌ --max-rounds 需要数字，得到 {rest[i]!r}')
                        return 1
                    i += 1
                    continue
            print(f'❌ 不认识的选项 {a!r}')
            return 1

        if stop_at:
            print(f'锚点 {len(stop_at)} 个，最多滚 {max_rounds} 轮')
        else:
            print(f'⚠ 没有 --stop-at，会滚满 {max_rounds} 轮（无锚点模式）')
        print()

        r = catchup(name, stop_at=stop_at or None, max_rounds=max_rounds,
                    forward=forward)
        if 'error' in r:
            # ★ 错误也要有 RESULT（第六轮 BUG-05 的配套）★
            #
            # 原来这里只有一句 `return 2` —— 机器那边什么结论都拿不到，
            # 只能看退出码猜原因。而「进不去会话」和「没有基线」
            # 都需要 2 种完全不同的处理动作，光一个 2 区分不出来。
            err = r.get('error') or ''
            print()
            if '没有基线' in err:
                print('RESULT=NO_BASELINE caught=0')
                print('# 没有起点，滚多少次都接不上 —— 这不是「滚得不够」。')
            else:
                print('RESULT=FAIL reason=cannot_enter_catchup')
                print(f'REASON_TEXT={err}')
            return 1

        # ---- 机器可读的结论 + 下一步 ----
        #
        # catchup 自己不会有「下一步」，但它能判断「补够了没有」：
        #   connected=True    命中锚点，补到了该补的地方 → 完事
        #   connected=False   滚满还没命中 → 说明缺口比 max_rounds 能覆盖的大
        print()
        if r.get('connected'):
            print(f'RESULT=OK caught={r.get("caught", 0)} connected=true')
            print('NEXT=none')
            print('# 已经接到上次读到的位置，不用再补了。')
        else:
            # ★ connected=false 不是 OK（第六轮 BUG-05）★
            #
            # 第六轮实测：没有基线时 catchup 空滚 4 次（4.6 秒、多次 dump），
            # 最后给的是 `RESULT=OK caught=16 connected=false` + exit 0。
            #
            # 问题在于：AGENTS.md 教 AI「先看退出码，再看 RESULT=」。
            # 这里两者都在说「成功」，只有中文正文在说「你走错路了」——
            # 而正文恰恰是文档建议「不要靠它判断」的那一层。
            # connected=false 被塞在 RESULT=OK 后面，解析器很容易丢掉。
            #
            # 所以：**没接上就不许叫 OK。** 换成一个机器读得懂的独立值，
            # 并给出非零退出码，让「滚了但没接到」成为一个能被发现的事件。
            print(f'RESULT=NOT_CONNECTED caught={r.get("caught", 0)} connected=false')
            print('# 注意：上面不是 OK。滚了，但**没有接上上次读到的位置**。')
            if r.get('forward'):
                # 正向模式不滚动，加大 --max-rounds 没有任何用。
                # 这时候「没接到锚点」的真实含义是「它已经被顶出一屏以上」。
                print('# 正向模式只读当前一屏，不滚动 —— 所以锚点不在这一屏。')
                print('# 说明那条已经被顶出可视区，读不到了（不是滚得不够）。')
                print('# 想往回找就换成向上补旧：')
                print(f'NEXT=catchup {name} --stop-at "<更早的锚点>"')
                print('# 或者直接接受「那几条没看到」，不影响继续用。')
            else:
                # 没接上：给出下一步，但明确说明两个方向
                print(f'NEXT=catchup {name} --max-rounds {max_rounds * 2}')
                print(f'# 滚了 {r.get("rounds", 0)} 轮没接到锚点，'
                      f'说明缺口更大。')
                print('# 两个选择：')
                print('#   ① 加大 --max-rounds 再滚一次（还要 1.2 秒/轮）')
                print('#   ② 缺口太大就上 Frida 读数据库（代价 90 秒 + 重启微信）')
                print('#      python scripts/wechat_read/hook_final.py <会话名>')
            # 没接上 → 退出码 1（「确定没达到目的」那一档）。
            # 和 send_v12 的语义保持一致：非 0 = 调用方该处理点什么。
            return 1
        return 0

    # 旧用法兜底：listen.py 群聊A
    #
    # 这里不判断 cmd 是不是拼错的子命令 —— 因为判断不了。
    # Team / Road / Read 全都是合法的会话名，也是合法的「拼写错误」。
    # 一律当会话名处理（先信用户），失败了再说。
    hint = _usage_hint(cmd)
    if hint:
        print(f'提示：{cmd!r} 不在子命令里，先当会话名处理。')
        print(f'      如果你是想用 {hint!r}，写法是：')
        print(f'          python scripts/listen.py {hint} <会话名>')
        print()

    r = listen(cmd)
    return 2 if 'error' in r else 0


if __name__ == '__main__':
    sys.exit(main())
