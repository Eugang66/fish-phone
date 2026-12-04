"""⚠ 已废弃：这是 PC 端方案，最终被手机端方案取代。
   保留仅作经验参考，不要运行。见 docs/PC-端尝试与失败.md。
"""

"""确认哪个账号的数据库有真实聊天记录。

发现：当前选的账号 wxid_EXAMPLE_MEMBER_C 的 message_0.db 只有 1 条消息。
可能：
  1. 这是新登录的账号，还没同步
  2. 聊天记录在 message_1.db / message_2.db（微信 4.x 分片）
  3. 其他账号才有数据

检查所有账号的所有 message_*.db。
"""

import glob
import os
import sqlite3
import sys

sys.stdout.reconfigure(encoding='utf-8')

ROOT = r'<WECHAT_DATA_DIR>'
DEC_ROOT = r'<REPO>\scripts\wechat_pc\tools\decrypted'


def inspect_db(path):
    """返回 (表名, 消息数) 或 None。"""
    try:
        conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'")
        tables = [r[0] for r in cur.fetchall()]
        result = []
        for t in tables:
            cur.execute(f'SELECT COUNT(*) FROM "{t}"')
            result.append((t, cur.fetchone()[0]))
        conn.close()
        return result
    except Exception as exc:  # noqa: BLE001
        return [('ERROR', str(exc)[:40])]


print('=== 1. 原始数据：所有账号的 message 目录 ===')
for acc in sorted(os.listdir(ROOT)):
    acc_path = os.path.join(ROOT, acc)
    if not os.path.isdir(acc_path) or not acc.startswith('wxid_'):
        continue
    msg_dir = os.path.join(acc_path, 'db_storage', 'message')
    if not os.path.isdir(msg_dir):
        continue
    dbs = sorted(f for f in os.listdir(msg_dir) if f.endswith('.db'))
    print()
    print('  账号: %s' % acc)
    for f in dbs:
        p = os.path.join(msg_dir, f)
        size = os.path.getsize(p)
        print('    %-28s %8.1f MB' % (f, size / 1024 / 1024))

print()
print('=== 2. 已解密的库：实际消息数 ===')
if not os.path.isdir(DEC_ROOT):
    print('  还没解密任何账号（只解密了当前账号）')
else:
    for f in sorted(glob.glob(os.path.join(DEC_ROOT, 'message', '*.db'))):
        name = os.path.basename(f)
        if 'message' not in name:
            continue
        res = inspect_db(f)
        print()
        print('  %s' % name)
        for t, n in res:
            print('    %-40s %s' % (t[:38], n))

print()
print('=== 3. 检查 message_1.db 是否存在（分片）===')
for acc in sorted(os.listdir(ROOT)):
    acc_path = os.path.join(ROOT, acc)
    if not os.path.isdir(acc_path) or not acc.startswith('wxid_'):
        continue
    msg_dir = os.path.join(acc_path, 'db_storage', 'message')
    if not os.path.isdir(msg_dir):
        continue
    shards = [f for f in os.listdir(msg_dir) if f.startswith('message_') and f.endswith('.db')]
    if len(shards) > 1:
        print('  %s: %r' % (acc, sorted(shards)))

print()
print('=== 4. session.db 看会话列表 ===')
sess = os.path.join(DEC_ROOT, 'session', 'session.db')
if os.path.exists(sess):
    conn = sqlite3.connect(f'file:{sess}?mode=ro', uri=True)
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = [r[0] for r in cur.fetchall()]
    print('  表: %r' % tables)
    if 'SessionTable' in tables:
        cur.execute('PRAGMA table_info(SessionTable)')
        cols = [c[1] for c in cur.fetchall()]
        print('  SessionTable 列: %r' % cols)
        cur.execute('SELECT COUNT(*) FROM SessionTable')
        print('  会话数: %d' % cur.fetchone()[0])
        # 打印几个
        try:
            cur.execute('SELECT * FROM SessionTable LIMIT 8')
            for row in cur.fetchall():
                print('    %r' % (row[:6],))
        except Exception as exc:  # noqa: BLE001
            print('  查询失败: %r' % exc)
    conn.close()
