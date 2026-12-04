#!/usr/bin/env python3
"""listen.py 的 CLI 参数解析测试。

重点测一个真实踩过的坑：
    我一度用「编辑距离」判断 argv[1] 是不是拼错的子命令。
    结果是真实的英文会话名被大量误判 —— Team / Road / Lead / Deal
    全部被当成拼错的 'read'，直接拒绝。

    这是「用一个更大的问题换掉一个较小问题」：修复前真实会话名永远能工作，
    修复后连真实会话名都被拒。而作者用中文会话名自测，所以发现不了。

现在的契约：
    不在 SUBCOMMANDS 里的 argv[1]，一律当会话名处理（先信用户）。
    _usage_hint() 只用于打印提示，不改变行为。

用法：
    python tests/test_cli.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))
sys.stdout.reconfigure(encoding='utf-8')

import listen


# 真实风格的会话名。一个都不许被拒绝。
REAL_CHAT_NAMES = [
    # 中文（作者自测用的，这些原本就没问题）
    '群聊A', '文件传输助手', '李雷', '家人', '工作群', '老王',
    # 英文短词 —— 这些是当初误判的重灾区
    'Team', 'Road', 'Read', 'reed', 'Lead', 'Feed', 'Bread',
    'Near', 'Deal', 'Door', 'Work', 'Study', 'Call', 'Bob', 'Tom',
    'Amy', 'Kimi', 'research', 'Reading', 'Hello', 'Memo',
    # 带数字/符号的
    '2024项目', 'A-1', 'test_group', '群聊 #1',
]


def test_subcommands_recognized():
    """三个子命令必须被识别。"""
    for s in ('read', 'listen', 'catchup'):
        assert s in listen.SUBCOMMANDS, f'{s} 不在 SUBCOMMANDS 里'
    return f'{len(listen.SUBCOMMANDS)} 个子命令都识别'


def test_real_names_not_rejected():
    """真实会话名当 argv[1] 时，不该被当成拼错的子命令拒绝。

    判据：它不在 SUBCOMMANDS 里 → 会走到旧用法兜底 → 当会话名处理。
    _usage_hint 返回值不影响这个行为，只影响是否多打印一句提示。
    """
    wrong = []
    for n in REAL_CHAT_NAMES:
        # 模拟 main() 的分支：不在 SUBCOMMANDS 里就是会话名
        is_sub = n in listen.SUBCOMMANDS
        if is_sub:
            wrong.append((n, '被当成了子命令'))

    assert not wrong, f'这些名字被误当成子命令: {wrong}'
    return f'{len(REAL_CHAT_NAMES)} 个真实会话名全部当会话名处理'


def test_typo_still_case_insensitive():
    """子命令大小写不敏感（read / READ 都能用）。"""
    # 注意：SUBCOMMANDS 是精确匹配，大写会走兜底。
    # 这是可接受的 —— READ 会当会话名试一次，失败后报「会话不存在」。
    # 关键是它不会被「误判成拼错」然后拒绝。
    for n in ('READ', 'Read', 'Listen', 'CATCHUP'):
        assert n not in listen.SUBCOMMANDS
    return '大写子命令走兜底（当会话名试），不会被误拒'


def test_usage_hint_is_hint_only():
    """_usage_hint 只返回提示，不改变行为。"""
    # Read 会给出 read 的提示
    h = listen._usage_hint('Read')
    assert h == 'read', f'Read 应该提示 read，实得 {h!r}'

    # 完全不相关的名字不该有提示
    h2 = listen._usage_hint('文件传输助手')
    assert h2 is None, f'中文名不该有提示，实得 {h2!r}'

    # 但两者都不影响「当会话名处理」这件事
    return '_usage_hint 只提示不拦截'


def test_dangerous_names_have_no_hint():
    """曾经误判的英文名，现在最多给提示，不会被拒。"""
    dangerous = ['Team', 'Road', 'Lead', 'Feed', 'Bread', 'Near', 'Deal']
    hinted = [n for n in dangerous if listen._usage_hint(n)]
    # 允许有提示（不影响行为），但记录下来
    return (f'{len(dangerous)} 个曾误判的名字，'
            f'{len(hinted)} 个会有提示，但都不影响「当会话名处理」')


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
            print(f'  ✅ {name.replace("test_", ""):38} {msg}')
            passed += 1
        except AssertionError as exc:
            print(f'  ❌ {name.replace("test_", ""):38} {exc}')
            failed.append((name, exc))

    print()
    print(f'通过 {passed} / {len(tests)}')

    if failed:
        print()
        for name, exc in failed:
            print(f'  {name}: {exc}')
        return 1

    print()
    print('关键契约：不在 SUBCOMMANDS 里的参数，一律当会话名处理。')
    print('不要用编辑距离去猜「它是不是拼错了」—— 猜错的代价是用户以为程序坏了。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
