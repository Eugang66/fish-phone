#!/usr/bin/env python3
"""查看接收到的通知记录。

直接读存储目录，不经过 HTTP，方便排查。
"""

import glob
import io
import json
import os
import sys
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

# ★ 存储目录必须和 wechat_notify_server.py 一致 ★
#
# 原来这里写的是 ~/.dsh/wechat-notify，而服务端写的是
# <仓库>/data/wechat-notify —— **两者从来不是同一个地方**，
# 所以这个脚本一直报「存储目录不存在」，根本看不到任何记录。
# 它坏了很久没人发现，因为没人真的用过它。
#
# 这类「同一件事写了两遍」的错误，本项目已经犯过多次。
# 所以现在统一从环境变量取，和服务端 watch.py 完全同一套规则：
#   WECHAT_NOTIFY_DIR 有值 → 用它
#   否则                  → <仓库根>/data/wechat-notify
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
STORE = Path(os.environ.get('WECHAT_NOTIFY_DIR')
             or _REPO_ROOT / 'data' / 'wechat-notify')


def load_all():
    recs = []
    for f in glob.glob(str(STORE / '*.jsonl')):
        for line in io.open(f, encoding='utf-8'):
            line = line.strip()
            if not line:
                continue
            try:
                recs.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    recs.sort(key=lambda r: r.get('time', 0))
    return recs


def main():
    if not STORE.exists():
        print(f'存储目录不存在: {STORE}')
        return 1

    recs = load_all()
    print(f'存储: {STORE}')
    print(f'共 {len(recs)} 条记录')
    print()

    if not recs:
        return 0

    # 按会话分组
    by_chat = {}
    for r in recs:
        by_chat.setdefault(r['chat'], []).append(r)

    for chat, items in by_chat.items():
        print(f'=== {chat} （{len(items)} 条）===')
        for r in items:
            t = datetime.fromtimestamp(r['time'] / 1000).strftime('%m-%d %H:%M:%S')
            sender = r.get('sender') or '(无前缀)'
            body = (r.get('body') or '').replace('\n', ' ⏎ ')
            extra = ''
            if (r.get('batched') or 1) > 1:
                extra = f'  [+{r["batched"] - 1} 条未展开]'
            imp = '  [!]' if r.get('important') else ''
            print(f'  [{t}] {sender}: {body}{extra}{imp}')
        print()

    return 0


if __name__ == '__main__':
    sys.exit(main())
