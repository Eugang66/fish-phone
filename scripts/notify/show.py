#!/usr/bin/env python3
"""查看接收到的通知记录。

直接读存储目录，不经过 HTTP，方便排查。
"""

import glob
import io
import json
import sys
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

STORE = Path.home() / '.dsh' / 'wechat-notify'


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
