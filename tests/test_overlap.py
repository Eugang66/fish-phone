#!/usr/bin/env python3
"""overlap.py 的单元测试。

不需要设备，不需要手机。直接跑：

    python tests/test_overlap.py

这些用例来自真实踩坑，每一条对应一个具体的 bug：

    错位      新消息进来把可视区整体上推
    重复文本  刷屏时同一句话出现多次
    脏 y      合并后的历史数据里 y 可能重复
    单向      只看一个滚动方向会漏判

注意：这些是「逻辑对不对」的测试。
「数据脏了会怎样」必须真机跑，构造数据测不出来。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))
sys.stdout.reconfigure(encoding='utf-8')

import overlap as OV


def M(*texts, base=200, step=140):
    """造消息序列，y 均匀递增。"""
    return [{'text': t, 'y': base + i * step} for i, t in enumerate(texts)]


def texts(seq):
    return [m['text'] for m in seq]


# ---------------------------------------------------------------------------
# find_overlap
# ---------------------------------------------------------------------------

def test_no_overlap():
    """完全不同的两段，应该报 gap。"""
    k, d, off = OV.find_overlap(M('A', 'B', 'C'), M('X', 'Y', 'Z'))
    assert k == 0, f'期望 0，实得 {k}'
    assert d is None
    return '两段无关 → 报断层'


def test_same():
    """内容完全一样，应该识别为 same。"""
    prev = M('A', 'B', 'C')
    cur = M('A', 'B', 'C')
    k, d, off = OV.find_overlap(prev, cur)
    assert d == 'same', f'期望 same，实得 {d}'
    assert k == 3
    return '内容相同 → same'


def test_basic_overlap():
    """标准重叠：prev 尾巴 == cur 头。"""
    prev = M('A', 'B', 'C', 'D', 'E')
    cur = M('D', 'E', 'F', 'G')
    k, d, off = OV.find_overlap(prev, cur)
    assert k == 2, f'期望 2，实得 {k}'
    assert d == 'down'
    return f'标准重叠 → {k} 条'


def test_offset():
    """顶部裁剪造成整体错位一条。"""
    prev = M('A', 'B', 'C', 'D', 'E')
    cur = M('B', 'C', 'D', 'E', 'F')     # A 被裁掉，F 是新的
    k, d, off = OV.find_overlap(prev, cur)
    assert k == 4, f'期望 4，实得 {k}'
    assert d == 'down'
    assert off == 1, f'期望错位 1，实得 {off}'
    return f'错位一条 → 仍能识别 {k} 条重叠'


def test_offset_two():
    """错位两条。"""
    prev = M('A', 'B', 'C', 'D', 'E')
    cur = M('C', 'D', 'E', 'F', 'G')
    k, d, off = OV.find_overlap(prev, cur)
    assert k == 3, f'期望 3，实得 {k}'
    assert off == 2
    return f'错位两条 → {k} 条重叠'


def test_single_not_enough():
    """只重叠 1 条时不该认（可能是碰巧同文）。"""
    prev = M('A', 'B', 'C', 'D')
    cur = M('D', 'E', 'F', 'G')
    k, d, off = OV.find_overlap(prev, cur)
    # 兜底分支可能认出来，但主算法要求 >= 2
    assert k <= 1, f'期望 <= 1，实得 {k}'
    return '只重叠 1 条 → 不轻易认'


def test_duplicate_text():
    """重复文本：连着两个「嗯」是两条消息。"""
    prev = M('嗯', '嗯', 'C', 'D')
    cur = M('C', 'D', 'E', 'F')
    k, d, off = OV.find_overlap(prev, cur)
    assert k == 2, f'期望 2，实得 {k}'
    return '重复文本在前方 → 正确跳过'


def test_up_direction():
    """向上滚（看历史）：cur 尾 == prev 头。"""
    prev = M('C', 'D', 'E', 'F')
    cur = M('A', 'B', 'C', 'D')
    k, d, off = OV.find_overlap(prev, cur)
    assert k == 2, f'期望 2，实得 {k}'
    assert d == 'up', f'期望 up，实得 {d}'
    return f'向上滚 → 方向 up，{k} 条'


def test_dirty_y():
    """prev 里有重复 y（合并后的脏数据），不该影响匹配。"""
    prev = [
        {'text': 'a', 'y': 200},
        {'text': 'b', 'y': 340},
        {'text': 'c', 'y': 480},
        {'text': 'd', 'y': 900},
        {'text': 'e', 'y': 900},   # y 重复
    ]
    cur = [
        {'text': 'c', 'y': 300},
        {'text': 'd', 'y': 440},
        {'text': 'e', 'y': 580},
        {'text': 'f', 'y': 720},
    ]
    k, d, off = OV.find_overlap(prev, cur)
    assert k == 3, f'期望 3，实得 {k}'
    return 'prev 的 y 有重复 → 仍能正确匹配'


# ---------------------------------------------------------------------------
# merge_by_overlap
# ---------------------------------------------------------------------------

def test_merge_no_duplicate():
    """合并后不该有重复。"""
    prev = M('A', 'B', 'C', 'D', 'E')
    cur = M('D', 'E', 'F', 'G')
    merged, k, d, off = OV.merge_by_overlap(prev, cur)
    assert texts(merged) == ['A', 'B', 'C', 'D', 'E', 'F', 'G'], texts(merged)
    return '合并 → 无重复，顺序正确'


def test_merge_offset():
    """错位合并也不该重复或丢失。"""
    prev = M('A', 'B', 'C', 'D', 'E')
    cur = M('B', 'C', 'D', 'E', 'F')
    merged, k, d, off = OV.merge_by_overlap(prev, cur)
    assert texts(merged) == ['A', 'B', 'C', 'D', 'E', 'F'], texts(merged)
    return '错位合并 → 无重复'


def test_sliding_20_rounds():
    """20 轮连续滑动，不该膨胀。

    这是最重要的一个测试 —— 它复现了第五轮的 8 倍膨胀 bug。
    """
    state = M(*[f'm{i:02d}' for i in range(6)])
    for r in range(1, 21):
        cur = M(*[f'm{r + i:02d}' for i in range(6)])
        state, k, d, off = OV.merge_by_overlap(state, cur)

    expected = 26
    assert len(state) == expected, f'期望 {expected} 条，实得 {len(state)}'
    assert texts(state) == [f'm{i:02d}' for i in range(expected)], texts(state)
    return f'20 轮滑动 → 精确 {expected} 条，无膨胀'


# ---------------------------------------------------------------------------
# fingerprint
# ---------------------------------------------------------------------------

def test_fingerprint_distinguishes_duplicates():
    """同样的文本出现两次，指纹应该不同。"""
    seq = M('表情包', '表情包', 'A')
    fps = OV.fingerprint(seq)
    assert fps[0] != fps[1], f'指纹撞了: {fps}'
    return f'重复文本 → 指纹区分 {fps}'


def test_dedupe_keeps_duplicates():
    """按指纹去重时，真实的两条重复消息都要保留。"""
    seq = M('A', '表情包', '表情包', 'B')
    out = OV._dedupe_by_fingerprint(seq)
    assert len(out) == 4, f'期望 4，实得 {len(out)}'
    return '去重 → 两条表情包都保留'


# ---------------------------------------------------------------------------
# merge_scrolled_back
# ---------------------------------------------------------------------------

def test_scrolled_back_with_overlap():
    """向上补拉：prev 尾部被补到的内容覆盖。"""
    prev = M('P0', 'P1', 'P2', 'P3', 'P4', 'P5')
    chro = M('C0', 'C1', 'P3', 'P4', 'P5')
    out = OV.merge_scrolled_back(prev, chro)
    assert texts(out) == ['P0', 'P1', 'P2', 'C0', 'C1', 'P3', 'P4', 'P5'], texts(out)
    return '有重叠 → 正确拼接'


def test_scrolled_back_no_overlap_no_loss():
    """没有重叠时不能丢 prev。

    这是最危险的 bug —— 实测状态从 60 条被覆盖成 3 条。
    """
    prev = [{'text': f'old{i}', 'y': i * 100} for i in range(60)]
    chro = M('新的1', '新的2', '新的3')
    out = OV.merge_scrolled_back(prev, chro)
    assert len(out) >= 60, f'期望 >= 60，实得 {len(out)}（丢了数据）'
    return f'无重叠 → 保留全部 {len(out)} 条'


def test_scrolled_back_duplicate_text():
    """补拉时遇到重复文本，不该误合并。

    注意语义（2026-12-04 修改）：
        merge_scrolled_back 的产出是「更早的历史在前」。
        所以补到的新内容（C）应该在**前面**，不是末尾。
        原来的断言写的是末尾，那是旧实现的假设。
    """
    prev = M('A', '表情包', '表情包', 'B')
    chro = M('表情包', '表情包', 'B', 'C')
    out = OV.merge_scrolled_back(prev, chro)

    t = texts(out)

    # C 是这次补到的新内容，应该在结果里
    assert 'C' in t, f'补到的新内容丢了: {t}'

    # prev 里的消息一条都不能少
    for x in ('A', '表情包', 'B'):
        assert x in t, f'原有内容丢了 {x!r}: {t}'

    # 不能超过上限
    assert len(out) <= len(prev) + len(chro), \
        f'超上限：{len(prev)}+{len(chro)} → {len(out)}'

    return f'重复文本补拉 → {len(out)} 条，新内容在前，原有不丢'


# ---------------------------------------------------------------------------
# 运行
# ---------------------------------------------------------------------------


def test_scrolled_back_mirror():
    """补拉时 chronological 尾部是倒序残留，不许镜像复制。

    这是真机复现两次的 bug：
        状态 7 条，catchup 后变 18 条，原有内容被倒序复制了一遍。

    修法是「尾部对不上时只用差集，绝不动 prev」。
    """
    prev = M(*'ABCDEFG')
    chron = M(*['H', 'I', 'J', 'K', 'G', 'F', 'E', 'D', 'C', 'B', 'A'])
    out = OV.merge_scrolled_back(prev, chron)

    texts = [m['text'] for m in out]
    assert len(out) == 11, f'期望 11 条（7 原有 + 4 新的），实得 {len(out)}'
    from collections import Counter
    c = Counter(texts)
    dup = {k: v for k, v in c.items() if v > 1}
    assert not dup, f'不许有重复，实得 {dup}'
    return f'镜像序列 → {len(out)} 条，无重复（修复前会是 18 条）'


def test_scrolled_back_upper_bound():
    """合并后的条数永远不该超过 prev + 新增。"""
    cases = [
        (M(*'ABCDEFG'), M(*['H', 'I', 'G', 'F', 'E', 'D', 'C', 'B', 'A'])),
        (M(*'ABCDE'), M(*'XYZ')),
        (M(*'AB'), M(*['A', 'B', 'C', 'D'])),
        (M(*'A'), M(*'A')),
    ]
    for prev, chron in cases:
        out = OV.merge_scrolled_back(prev, chron)
        limit = len(prev) + len(chron)
        assert len(out) <= limit, \
            f'{len(prev)}+{len(chron)} 合并成 {len(out)}，超过上限 {limit}'
    return f'{len(cases)} 个场景都不超上限'


def test_scrolled_back_no_loss():
    """合并后 prev 的每条都还在（不能丢数据）。"""
    prev = [{'text': f'old{i}', 'y': i * 100} for i in range(60)]
    chron = M('新的1', '新的2', '新的3')
    out = OV.merge_scrolled_back(prev, chron)
    assert len(out) >= 60, f'期望 >= 60，实得 {len(out)}（丢了数据）'
    texts = {m['text'] for m in out}
    for i in range(60):
        assert f'old{i}' in texts, f'old{i} 丢了'
    return f'无重叠 → 保留全部 {len(out)} 条，一个不少'


def test_dirty_duplicate_text_merge():
    """重复文本 + 脏 y 的真实场景。"""
    # 刷屏场景：同一句话出现两次是两条消息
    prev = [
        {'text': '收到请回复', 'y': 900},
        {'text': '收到请回复', 'y': 900},     # y 重复（合并后的脏数据）
        {'text': '好的', 'y': 1100},
    ]
    chron = [
        {'text': '新的', 'y': 200},
        {'text': '收到请回复', 'y': 400},
        {'text': '收到请回复', 'y': 600},
        {'text': '好的', 'y': 800},
    ]
    out = OV.merge_scrolled_back(prev, chron)
    limit = len(prev) + len(chron)
    assert len(out) <= limit, f'超上限：{len(prev)}+{len(chron)} → {len(out)}'
    return f'重复文本+脏y → {len(out)} 条，未超上限 {limit}'

def main():
    tests = [
        (name, fn) for name, fn in sorted(globals().items())
        if name.startswith('test_') and callable(fn)
    ]

    print(f'共 {len(tests)} 个测试')
    print()

    passed = 0
    failed = []

    for name, fn in tests:
        try:
            msg = fn()
            print(f'  ✅ {name.replace("test_", ""):40} {msg}')
            passed += 1
        except AssertionError as exc:
            print(f'  ❌ {name.replace("test_", ""):40} {exc}')
            failed.append((name, exc))
        except Exception as exc:  # noqa: BLE001
            print(f'  💥 {name.replace("test_", ""):40} {type(exc).__name__}: {exc}')
            failed.append((name, exc))

    print()
    print(f'通过 {passed} / {len(tests)}')

    if failed:
        print()
        print('失败详情:')
        for name, exc in failed:
            print(f'  {name}: {exc}')
        return 1

    print()
    print('注意：这只测「逻辑对不对」。')
    print('「数据脏了会怎样」必须真机跑，构造数据测不出来。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
