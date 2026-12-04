#!/usr/bin/env python3
"""文档自检：防止「文档和代码不同步」这类问题复发。

为什么需要这个：
    这个仓库的 P0 级问题，连续两轮都是同一类：
        第一轮：17 处 fish/ 死链
        第二轮：新写的 AGENTS.md 又把 4-9 抄成 4-14
    人工同步已经证明不可靠。所以让脚本检查。

检查四项：
    1. 文档里的路径引用，目标是否真的存在
    2. 关键数字（4-9 这种）是否只有一个来源
    3. AGENTS.md 列的 skill 名 == 实际 frontmatter 的 name
    4. 文档里的命令，脚本文件是否存在

用法：
    python tests/check_docs.py

退出码：0 全部通过 / 1 有问题
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.stdout.reconfigure(encoding='utf-8')

# 关键数字：只允许这一个值
CAPACITY = '4-9'
CAPACITY_BAD = ['4-14', '4–14', '4～14']

# 路径引用的前缀
PATH_PREFIXES = ('scripts/', 'skills/', 'docs/', 'tests/')

# 运行时生成的路径（文档里可以引用，但仓库里不该存在）
RUNTIME_PATHS = {
    'scripts/.listen_state.json',
    'scripts/.listen_state.json.bak',
    'scripts/wechat_read/android_messages.json',
    'scripts/wechat_read/ui_timeline.json',
    'scripts/wechat_read/android_fused.json',
    'scripts/wechat_read/android_clean.json',
    'scripts/wechat_read/聊天记录.txt',
    'scripts/notify/_sf.db',
}

# 检查时跳过这些（历史文档允许过期）
SKIP_FILES = {
    'docs/STATUS.md',                     # 已加过期标记，内容就是历史快照
    'docs/test-reports/',                 # 测试报告是当时的事实记录，不改
}


def should_skip(p):
    rel = str(p.relative_to(ROOT)).replace('\\', '/')
    for s in SKIP_FILES:
        if rel.startswith(s) or rel == s:
            return True
    return False


def check_paths(fails):
    """文档里的路径引用，目标必须存在。"""
    print('【1】文档路径引用')

    total = 0
    bad = 0
    for p in ROOT.rglob('*.md'):
        if '.git' in str(p) or should_skip(p):
            continue
        t = p.read_text('utf-8', errors='ignore')
        for m in re.finditer(r'(?:' + '|'.join(PATH_PREFIXES) + r')[\w./-]+', t):
            ref = m.group().rstrip('.,)）:：`')
            total += 1

            # 运行时生成的文件不在仓库里，但文档引用它们是对的
            if ref in RUNTIME_PATHS:
                continue

            if not (ROOT / ref).exists():
                bad += 1
                line = t[:m.start()].count('\n') + 1
                fails.append(f'{p.relative_to(ROOT)}:{line} 路径不存在: {ref}')

    if bad:
        print(f'  ❌ {bad} / {total} 条引用无效')
    else:
        print(f'  ✅ {total} 条引用全部有效')


def check_numbers(fails):
    """关键数字只允许一个值。"""
    print()
    print(f'【2】关键数字（容量应为 {CAPACITY}）')

    bad = 0
    for p in ROOT.rglob('*.md'):
        if '.git' in str(p) or should_skip(p):
            continue
        t = p.read_text('utf-8', errors='ignore')
        for wrong in CAPACITY_BAD:
            if wrong in t:
                bad += 1
                for i, line in enumerate(t.split('\n'), 1):
                    if wrong in line:
                        fails.append(f'{p.relative_to(ROOT)}:{i} '
                                     f'数字过时: {wrong}（应为 {CAPACITY}）')

    if bad:
        print(f'  ❌ {bad} 处用了过时数字')
    else:
        print('  ✅ 无过时数字')


def check_skill_names(fails):
    """AGENTS.md 列的 skill 名 == 实际 frontmatter 的 name。"""
    print()
    print('【3】skill 名一致性')

    # 实际 frontmatter
    actual = {}
    for d in sorted((ROOT / 'skills').iterdir()):
        if not d.is_dir():
            continue
        f = d / 'SKILL.md'
        if not f.exists():
            fails.append(f'skills/{d.name}/ 里没有 SKILL.md')
            continue
        t = f.read_text('utf-8', errors='ignore')
        m = re.search(r'^name:\s*(\S+)', t, re.M)
        if not m:
            fails.append(f'skills/{d.name}/SKILL.md 缺 name: 字段')
            continue
        actual[d.name] = m.group(1)

    if not actual:
        print('  ❌ 一个 skill 都没解析出来')
        return

    # AGENTS.md 里列的名字
    agents = ROOT / 'AGENTS.md'
    if not agents.exists():
        print('  ⚠ 没有 AGENTS.md，跳过')
        return

    at = agents.read_text('utf-8', errors='ignore')
    listed = set(re.findall(r'\b(android-[\w-]+|wechat-[\w-]+)\b', at))

    missing = set(actual.values()) - listed
    extra = listed - set(actual.values())

    if missing:
        for n in sorted(missing):
            fails.append(f'AGENTS.md 没提到实际存在的 skill: {n}')
    if extra:
        for n in sorted(extra):
            fails.append(f'AGENTS.md 提到了不存在的 skill: {n}')

    if missing or extra:
        print(f'  ❌ 实有 {len(actual)} 个，AGENTS.md 列出 {len(listed)} 个，对不上')
    else:
        print(f'  ✅ {len(actual)} 个 skill 名一致')


def check_commands(fails):
    """文档里 `python scripts/xxx.py` 这类命令，脚本必须存在。"""
    print()
    print('【4】命令里的脚本存在性')

    total = 0
    bad = 0
    for p in ROOT.rglob('*.md'):
        if '.git' in str(p) or should_skip(p):
            continue
        t = p.read_text('utf-8', errors='ignore')
        for m in re.finditer(r'python\s+(scripts/[\w./-]+\.(?:py|bat))', t):
            ref = m.group(1)
            total += 1
            if not (ROOT / ref).exists():
                bad += 1
                line = t[:m.start()].count('\n') + 1
                fails.append(f'{p.relative_to(ROOT)}:{line} 脚本不存在: {ref}')

    if bad:
        print(f'  ❌ {bad} / {total} 条命令指向不存在的脚本')
    else:
        print(f'  ✅ {total} 条命令的脚本都存在')


def main():
    print('=' * 62)
    print('文档自检')
    print('=' * 62)
    print()

    fails = []
    check_paths(fails)
    check_numbers(fails)
    check_skill_names(fails)
    check_commands(fails)

    print()
    print('=' * 62)

    if fails:
        print(f'❌ {len(fails)} 个问题')
        print()
        for f in fails:
            print(f'  {f}')
        print()
        print('这些是「文档和代码不同步」。修完再提交。')
        return 1

    print('✅ 全部通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())
