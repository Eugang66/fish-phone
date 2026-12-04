#!/usr/bin/env python3
"""重叠检测与合并：判断两次读到的消息序列能不能接上。

纯函数，无外部依赖。被两层共用：
  listen.py     读（catchup 判断什么时候可以停）
  send_v12.py   发（点发送前后各 dump 一次，对比头尾）

判据（2026-12-03 实测调出來的）：
  · 至少 MIN_OVERLAP(=2) 条连续匹配
    1 条不够：「嗯」「哈哈」这种重复文本很常见，
    单条匹配会把不同位置的相同消息误认成同一条。
  · 允许错位
    新消息进来时微信把可视区整体上推，最早那条被挤出顶部，
    两次读取会整体错开一条：
        prev = [A B C D E F G]
        cur  =     [B C D E F G H]
    真实重叠 6 条，但严格按「prev 尾 == cur 头」永远匹配不上。
  · 只校验 y 单调递增，不校验间距绝对值
    顶部裁剪会改变最上面那条的间距，比绝对值必然误判。

合并规则（2026-12-03 修正）：
  之前的 merge 用 (text, y) 当去重键，但 y 是屏幕坐标会变，
  同一条消息滚动后 y 变了就被当成新消息，导致状态文件越用越脏
  （实测 10 次读取 10 次产生重复，重复种类还在累积）。

  现在改成基于「重叠位置」做切片拼接，不做逐条去重：
    prev 的前 offset 条 + prev[offset:] + cur[overlap:]
  因为重叠关系已经确立了对应位置，直接切片就不会重复。
"""

MIN_OVERLAP = 2


def _texts(seq):
    return [m['text'] for m in seq]


def _ascending(seq):
    """y 是否单调不减。

    为什么是 `<=` 不是 `<`：
        合并后的序列里，同一条消息可能以相同的 y 出现两次
        （prev[offset:] 里的和新窗口 cur[k:] 里的渲染位置相同）。
        用严格小于会把这种正常情况判成乱序，
        进而否决本来正确的重叠匹配。

    这个校验本身也只是「软保险」：
        真正的防误匹配靠 MIN_OVERLAP=2（两条连续文本相同）。
        连续两条都同文且位置也大致对得上，碰巧的概率已经极低。
        所以这里宁可放宽，不要误伤。
    """
    ys = [m['y'] for m in seq]
    return all(ys[i] <= ys[i + 1] for i in range(len(ys) - 1))


def find_overlap(prev, cur):
    """找两次读取的重叠。

    返回 (重叠条数, 方向, 错位量)。
    方向: 'down' 有新消息 / 'up' 看历史 / 'same' 没变化 / None 接不上
    """
    if not prev or not cur:
        return 0, None, 0

    if _texts(prev) == _texts(cur):
        return len(cur), 'same', 0

    max_k = min(len(prev), len(cur))
    if max_k < MIN_OVERLAP:
        return 0, None, 0

    # 方向 down：cur 的前段来自 prev 的后段（可能有错位）
    # prev[start:start+k] == cur[:k]
    #
    # 只校验 cur 的 y 是递增的。prev 是历史累积数据，里面的 y 是
    # 多次合并留下的旧屏幕坐标，本身就可能重复或乱序（同一条消息
    # 在不同时刻 y 不同），拿它做校验会否决掉本来正确的匹配。
    # （第五轮测试的 15 轮膨胀 8 倍就是这个原因）
    cur_asc = _ascending(cur)
    for k in range(max_k, MIN_OVERLAP - 1, -1):
        for start in range(0, len(prev) - k + 1):
            tail = prev[start:start + k]
            head = cur[:k]
            if (_texts(tail) == _texts(head)
                    and _ascending(head)
                    and (cur_asc or _ascending(tail))):
                return k, 'down', start

    # 方向 up：cur 的后段来自 prev 的前段（滚过头了）
    # cur[start:start+k] == prev[:k]
    for k in range(max_k, MIN_OVERLAP - 1, -1):
        for start in range(0, len(cur) - k + 1):
            tail = cur[start:start + k]
            head = prev[:k]
            if (_texts(tail) == _texts(head) and _ascending(tail)):
                return k, 'up', start

    # 兜底：只有 1 条重叠时，用「上次最后一条」做锚点
    last_text = prev[-1]['text']
    for i, m in enumerate(cur):
        if m['text'] == last_text:
            k = 0
            for a, b in zip(reversed(prev), cur[i::-1]):
                if a['text'] != b['text']:
                    break
                k += 1
            if k > 0:
                return k, 'down', len(prev) - k

    return 0, None, 0


def fingerprint(seq):
    """给序列里的每条消息算一个稳定指纹。

    为什么需要这个：
        文本不能当键 —— 刷屏和表情包会重复（连着两个「表情包」是两条消息）。
        y 坐标也不能当键 —— 滚动后会变。
        所以用「文本 + 该文本在序列里第几次出现」组合：
            '表情包#0', '表情包#1'
        同一次读取里，这个组合是唯一的。
        跨次读取时，只要消息的相对顺序没变，同一个组合还是指向同一条。

    局限：
        如果整段被裁掉后重复计数重新开始，指纹会错位。
        但配合重叠检测的锚点，实际影响很小。
    """
    seen = {}
    out = []
    for m in seq:
        t = m['text']
        n = seen.get(t, 0)
        seen[t] = n + 1
        out.append(f'{t}#{n}')
    return out


def merge_by_overlap(prev, cur):
    """用重叠检测和指纹对齐，合并两次读取。

    这是唯一该用的合并入口。它做的事：
      1. 找重叠（方向、错位量）
      2. 按指纹对齐，不按文本、不按 y
      3. 重叠部分只保留一份

    返回 (合并后的序列, 重叠条数, 方向, 错位量)
    """
    if not prev:
        return list(cur), 0, None, 0
    if not cur:
        return list(prev), 0, None, 0

    k, direction, offset = find_overlap(prev, cur)

    if k > 0 and direction == 'up':
        # cur 更早：cur[-k:] == prev[:k]（或错位）
        # 用指纹拼：cur 全部 + prev 去掉开头那 k 条
        out = list(cur) + list(prev[k:])
        return out, k, direction, offset

    if k > 0:
        # down：prev[offset:offset+k] == cur[:k]
        out = list(prev[:offset]) + list(prev[offset:]) + list(cur[k:])
        return _dedupe_by_fingerprint(out), k, direction, offset

    # 接不上：保守地并集，按指纹去重
    return _dedupe_by_fingerprint(list(prev) + list(cur)), 0, None, 0


def _dedupe_by_fingerprint(seq):
    """按指纹去重，保留第一次出现的顺序。

    注意：这不是「按文本去重」。
    两条内容相同但位置不同的消息，指纹不同（#0 和 #1），都会保留。
    """
    fps = fingerprint(seq)
    seen = set()
    out = []
    for m, fp in zip(seq, fps):
        if fp in seen:
            continue
        seen.add(fp)
        out.append(m)
    return out


def merge_scrolled_back(prev, chronological):
    """合并「向上滚动补到的一段」和「之前的状态」。

    场景：
        prev         = [P0 P1 P2 P3 P4 P5]        之前的状态（旧→新）
        chronological= [C0 C1 P3 P4 P5]           向上滚补到的一段（也旧→新）

    两段的**尾部**重叠（都结束在最新的那条），chronological 往前延伸得更多。
    结果应该是：
        [P0 P1 P2 C0 C1 P3 P4 P5]
        └─ prev 独有的前段 ─┘└──── chronological ────┘

    尾部对不上时（k=0）怎么办 —— 这里踩过两次坑：

        第一次修：直接返回 chronological
            → 状态从 60 条被覆盖成 3 条，57 条历史全没了

        第二次修：prev + chronological 再按指纹去重
            → 状态从 7 条膨胀到 18 条，原有内容被镜像复制了一遍

    第二次为什么失败：
        fingerprint 算的是「文本 + 该文本在**本序列**里第几次出现」。
        两段拼起来之后序号重新计过，同一个 A 在 prev 里是 A#0，
        在 chron 里也算 A#0，但拼接后变成 A#0 和 A#7 —— 撞不上，
        于是全部保留，形成镜像。

    现在（第三次，最保守）：
        尾部接不上时，不碰 prev。只把 chronological 里「prev 没有的」
        插到前面。用**多重集**判断，不是 set —— 因为同一条消息可以出现多次。

        prev = [A B C D E F G]（7 条）
        chron = [H I J K G F E D C B A]（屏幕上滚出来的，含倒序残留）
        → extra = [H I J K]，结果 = H I J K + A B C D E F G = 11 条 ✅

        宁可少补，不可多存。补少了下次还能再补，存脏了会一直传下去。
    """
    if not prev:
        return list(chronological)
    if not chronological:
        return list(prev)

    # 从尾部往前找最长公共尾段
    k = 0
    for kk in range(min(len(prev), len(chronological)), 0, -1):
        if _texts(prev[-kk:]) == _texts(chronological[-kk:]):
            k = kk
            break

    if k > 0:
        # prev 里在重叠区之前的那部分，接在 chronological 前面
        head = list(prev[:len(prev) - k])
        return head + list(chronological)

    # 尾部接不上：只用差集，绝不动 prev
    return _prepend_new(prev, chronological)


def _prepend_new(prev, chronological):
    """把 chronological 里 prev 没有的内容插到 prev 前面。

    用多重集计数，因为同一条消息可以出现多次：
        prev 里有 2 个「嗯」，chron 里有 3 个 → 只有多的那 1 个算新。

    为什么不用指纹：
        指纹依赖「在本序列里的序号」，而两个独立序列各自从 #0 开始算，
        拼起来序号就错位了。
        多重集计数不依赖序号，跨序列也成立。
    """
    from collections import Counter

    budget = Counter(m['text'] for m in prev)
    extra = []
    for m in chronological:
        t = m['text']
        if budget[t] > 0:
            budget[t] -= 1          # 这条 prev 里已经有了，跳过
            continue
        extra.append(m)             # prev 里没有，是补到的新内容

    # 新内容在时间上更早，插到前面
    return extra + list(prev)


def merge(prev, cur, overlap, direction, offset=0):
    """按重叠位置切片拼接（保留旧接口，内部走指纹去重）。

    建议改用 merge_by_overlap()，它会自己算重叠。
    """
    if not prev:
        return list(cur)
    if not cur:
        return list(prev)

    if overlap <= 0:
        out = list(prev) + list(cur)
    elif direction == 'up':
        out = list(cur) + list(prev[overlap:])
    else:
        head = list(prev[:offset]) if offset > 0 else []
        out = head + list(prev[offset:]) + list(cur[overlap:])

    return _dedupe_by_fingerprint(out)


def new_messages(prev, cur):
    """cur 里哪些是 prev 没有的（按文本判）。"""
    old = {m['text'] for m in prev}
    return [m for m in cur if m['text'] not in old]
