#!/usr/bin/env python3
"""工具清单自检：scripts/ 下有没有被偷偷加/删过东西。

为什么需要这个
--------------
AI 在遇到「工具做不到」时，最容易做的事是**写一个新工具**。
写完之后它不会觉得自己越界了 —— 它觉得自己在解决问题。

但这个仓库的前提是：**工具已经跑通了**。
多出来的文件，九成是同一件事的第二个版本，
而两个版本会各自演化，最后谁也不知道哪个是准的。

所以这个自检不是在检查代码质量，是在检查**边界**：

    磁盘上有、MANIFEST 里没有   → 你新写了一个东西
    MANIFEST 里有、磁盘上没有   → 有人删了/改了名

两种都报红。红的意思是「停下来，先搞清楚现状」。

★ 报红时不要做的第一件事：去改 MANIFEST 让它变绿。
   MANIFEST 是答案，不是待办。改它等于改考卷答案。

用法
----
    python tests/check_manifest.py
    python tests/check_manifest.py --list     # 打印清单，方便对照

退出码
------
    0   一致
    1   有不一致（会打印该做什么）
    2   找不到 MANIFEST 本身
"""

import sys
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / 'scripts'
MANIFEST = SCRIPTS / 'MANIFEST.txt'

VALID_STATES = {'ok', 'partial', 'skeleton', 'failed'}

# 不参与比对的目录。__pycache__ 是编译产物，不是工具。
SKIP_DIRS = {'__pycache__'}


def scan_disk():
    """磁盘上实际存在的 .py，返回相对路径集合（用 / 分隔）。"""
    found = set()
    if not SCRIPTS.is_dir():
        return found
    for p in SCRIPTS.rglob('*.py'):
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        rel = p.relative_to(ROOT).as_posix()
        found.add(rel)
    return found


def parse_manifest():
    """解析清单。

    返回 (entries, problems)
        entries  {path: (state, note)}
        problems 清单文件自身的格式问题
    """
    entries = {}
    problems = []

    if not MANIFEST.exists():
        return None, problems

    for lineno, raw in enumerate(MANIFEST.read_text(encoding='utf-8').splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue

        parts = line.split(None, 2)
        path = parts[0]

        if len(parts) < 2:
            problems.append(f'MANIFEST.txt:{lineno} 缺状态: {line!r}')
            continue

        state = parts[1]
        note = parts[2] if len(parts) > 2 else ''

        if state not in VALID_STATES:
            problems.append(
                f'MANIFEST.txt:{lineno} 状态 {state!r} 不合法'
                f'（只能是 {", ".join(sorted(VALID_STATES))}）'
            )
            continue

        if path in entries:
            problems.append(f'MANIFEST.txt:{lineno} 重复登记: {path}')
            continue

        entries[path] = (state, note)

    return entries, problems


def main():
    args = sys.argv[1:]

    entries, problems = parse_manifest()

    if entries is None:
        print(f'❌ 找不到清单: {MANIFEST}')
        print()
        print('  这个文件是「应该存在哪些 .py」的唯一答案。')
        print('  恢复它： git checkout -- scripts/MANIFEST.txt')
        return 2

    if args and '--list' in args:
        print(f'{"状态":<9} 路径')
        print('-' * 66)
        for path in sorted(entries):
            state, note = entries[path]
            print(f'{state:<9} {path}')
            if note:
                print(f'{"":<9}   {note}')
        print()
        print(f'共 {len(entries)} 个')
        return 0

    disk = scan_disk()
    listed = set(entries)

    extra = sorted(disk - listed)
    missing = sorted(listed - disk)

    print('=' * 62)
    print('工具清单自检')
    print('=' * 62)
    print()
    print(f'  磁盘上  {len(disk)} 个 .py')
    print(f'  清单里  {len(listed)} 个')
    print()

    # 清单自身的格式问题
    if problems:
        print(f'【0】MANIFEST.txt 格式')
        for p in problems:
            print(f'  ❌ {p}')
        print()

    ok = not problems and not extra and not missing

    if extra:
        print(f'【1】磁盘上有、清单里没有：{len(extra)} 个')
        for p in extra:
            print(f'  ❌ {p}')
        print()

    if missing:
        print(f'【2】清单里有、磁盘上没有：{len(missing)} 个')
        for p in missing:
            print(f'  ❌ {p}')
        print()

    if ok:
        print('✅ 一致。scripts/ 下的文件没有被加过或删过。')
        print()
        return 0

    # ---- 报红，并给出「该做什么」 ------------------------------------
    print('=' * 62)
    print('❌ 不一致')
    print('=' * 62)
    print()

    if extra:
        print('你（或上一个 AI）往 scripts/ 里加了新的 .py 文件。')
        print()
        print('  ★ 先不要做的三件事：')
        print('    1. 不要改 MANIFEST.txt 让它变绿 —— 那是改答案')
        print('    2. 不要删掉新文件假装没发生')
        print('    3. 不要继续基于它开发')
        print()
        print('  应该做的：')
        print()
        print('    这个动作说明「原始的使用流程走错了一遍」。')
        print()
        print('    1. 停下手上的事，回到 AGENTS.md 从头读一遍')
        print('       —— 特别是第三节的能力清单，看你要的功能是不是已经有了')
        print()
        print('    2. 跑 python scripts/check_env.py')
        print('       —— 环境不对时，任何工具都会表现得像「缺功能」')
        print()
        print('    3. 跑 python scripts/history.py --status')
        print('       —— 没建基线时 catchup 必然失败，那不是工具的问题')
        print()
        print('    4. 如果你确定现有的确实做不到，读 inner/闸门.md')
        print('       —— 它写了「什么情况下才允许写新工具」，'
              '包括必须满足的条件')
        print()
        print('    真的通过了闸门，再把新文件登记进 MANIFEST.txt，'
              '并在 inner/ 里补一份说明。')
        print()
        print('  换句话说：先把「怎么用现有的工具」研究清楚，'
              '再决定要不要新开发。')
        print()

    if missing:
        print('清单里登记的文件不存在了。')
        print()
        print('  可能是：')
        print('    · 被删了          → git status 看看，git checkout 恢复')
        print('    · 改名了          → 改回来，或者同时更新清单')
        print('    · 移到了子目录    → 清单里的路径要跟着改')
        print()
        print('  如果是有意删除，必须同时做到：')
        print('    1. 从 MANIFEST.txt 删掉那一行')
        print('    2. 检查 AGENTS.md / README.md / skills 里有没有引用它')
        print('       跑 python tests/check_docs.py 会告诉你')
        print()

    return 1


if __name__ == '__main__':
    sys.exit(main())
