#!/usr/bin/env python3
"""listen.read_visible 的发言人归属测试。

这条判据是第二轮测试实测调出来的，前后错了三版：

    第一版：右边界 >= 900 算我
        → 对方的长消息 x2=912，被判成我的  ❌

    第二版：左边界 <= 220 算别人
        → 我发的满宽消息 x1=168，被判成别人的  ❌

    第三版（现在）：用头像节点
        每条消息旁边有头像（rid 结尾 bk1，content-desc = "X头像"）
        和气泡纵向重叠最多的那个头像，就是这条消息的主人
        右边界 >= 900 的头像是我的

实测：群里两人故意换昵称说「我是联系人B」，按头像仍分得清。

用法：
    python tests/test_speaker.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))
sys.stdout.reconfigure(encoding='utf-8')

import listen as L


def xml_of(*nodes):
    """拼一段 UI 树 XML。V.ATTR 只认双引号，所以这里必须用双引号。"""
    body = '\n'.join(nodes)
    return f'<hierarchy>\n{body}\n</hierarchy>'


def avatar(desc, x1, y1, x2, y2):
    return (f'<node text="" resource-id="com.tencent.mm:id/bk1" '
            f'content-desc="{desc}" bounds="[{x1},{y1}][{x2},{y2}]" />')


def bubble(text, x1, y1, x2, y2):
    return (f'<node text="{text}" resource-id="com.tencent.mm:id/bkl" '
            f'content-desc="" bounds="[{x1},{y1}][{x2},{y2}]" />')


def test_group_attribution():
    """群聊：三个人轮着说。"""
    xml = xml_of(
        avatar('联系人B头像', 16, 200, 136, 320),
        bubble('你好', 156, 210, 600, 300),
        avatar('群聊B头像', 16, 400, 136, 520),
        bubble('在吗', 156, 410, 500, 500),
        avatar('联系人D头像', 924, 600, 1044, 720),
        bubble('我在', 400, 610, 924, 700),
    )
    msgs = L.read_visible(xml)

    assert len(msgs) == 3, f'期望 3 条，实得 {len(msgs)}'
    assert msgs[0]['who'] == '联系人B' and msgs[0]['mine'] is False
    assert msgs[1]['who'] == '群聊B' and msgs[1]['mine'] is False
    assert msgs[2]['who'] == '我' and msgs[2]['mine'] is True
    return '群聊三人 → 归属全对'


def test_long_other_message():
    """对方的长消息右边界接近我的，不能误判。

    这是第一版判据挂掉的地方：
        对方长消息 x2=912，我的 x2=924，只差 12px
        用 900 当阈值必然误判成「我发的」
    """
    xml = xml_of(
        avatar('联系人B头像', 16, 200, 136, 320),
        bubble('很长的一条消息内容占满整行', 156, 210, 912, 400),
    )
    msgs = L.read_visible(xml)

    assert len(msgs) == 1
    assert msgs[0]['mine'] is False, '长消息被判成我发的了（错）'
    assert msgs[0]['who'] == '联系人B'
    return '对方长消息（x2=912）→ 没误判'


def test_my_wide_message():
    """我发的满宽消息左边界很小，不能误判成别人的。

    这是第二版判据挂掉的地方：
        我的满宽消息 x1=168，用 <=220 判断会误判成别人。
    """
    xml = xml_of(
        avatar('联系人D头像', 924, 600, 1044, 720),
        bubble('我发的一条很长的消息', 168, 610, 924, 800),
    )
    msgs = L.read_visible(xml)

    assert len(msgs) == 1
    assert msgs[0]['mine'] is True, '我的满宽消息被判成别人了（错）'
    assert msgs[0]['who'] == '我'
    return '我的满宽消息（x1=168）→ 没误判'


def test_consecutive_same_sender():
    """同一个人连发多条，每条都要归属正确。

    测试员的坑：去重逻辑把连续同名 sender 吞掉了，
    结果只有第一条拿到昵称。
    """
    xml = xml_of(
        avatar('联系人B头像', 16, 200, 136, 320),
        bubble('第一句', 156, 210, 600, 300),
        bubble('第二句', 156, 320, 600, 410),
        bubble('第三句', 156, 430, 600, 520),
    )
    msgs = L.read_visible(xml)

    assert len(msgs) == 3, f'期望 3 条，实得 {len(msgs)}'
    for m in msgs:
        assert m['who'] == '联系人B', f'第 {msgs.index(m)+1} 条归属错了: {m["who"]}'
    return '连发三条 → 每条都有昵称'


def test_no_avatar_fallback():
    """单聊页面可能没头像，退回用右边界粗判。"""
    xml = xml_of(
        bubble('对方说的', 156, 200, 600, 300),
        bubble('我说的', 400, 400, 924, 500),
    )
    msgs = L.read_visible(xml)

    assert len(msgs) == 2
    assert msgs[0]['mine'] is False
    assert msgs[1]['mine'] is True
    return '无头像 → 退回右边界判断'


def test_speakers_dedup():
    """speakers 要去重。"""
    xml = xml_of(
        avatar('联系人B头像', 16, 200, 136, 320),
        bubble('A', 156, 210, 600, 300),
        avatar('联系人B头像', 16, 400, 136, 520),
        bubble('B', 156, 410, 600, 500),
    )
    msgs = L.read_visible(xml)
    speakers = []
    for m in msgs:
        if m['who'] and m['who'] not in speakers:
            speakers.append(m['who'])

    assert speakers == ['联系人B'], f'期望 [联系人B]，实得 {speakers}'
    return '同一个人两条 → speakers 只出现一次'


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
            print(f'  ✅ {name.replace("test_", ""):30} {msg}')
            passed += 1
        except AssertionError as exc:
            print(f'  ❌ {name.replace("test_", ""):30} {exc}')
            failed.append((name, exc))
        except Exception as exc:  # noqa: BLE001
            print(f'  💥 {name.replace("test_", ""):30} {type(exc).__name__}: {exc}')
            failed.append((name, exc))

    print()
    print(f'通过 {passed} / {len(tests)}')

    if failed:
        print()
        for name, exc in failed:
            print(f'  {name}: {exc}')
        return 1

    print()
    print('判据来源：头像节点的 content-desc，不是气泡边界。')
    print('气泡边界不可靠——对方长消息 x2=912，我的 x2=924，只差 12px。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
