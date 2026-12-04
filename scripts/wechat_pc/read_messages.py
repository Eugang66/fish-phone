"""⚠ 已废弃：这是 PC 端方案，最终被手机端方案取代。
   保留仅作经验参考，不要运行。见 docs/PC-端尝试与失败.md。
"""

"""读取解密后的微信 4.x 消息数据库。

关键发现（从解密输出）：
  message_0.db 的表：
    - Name2Id                              名字映射
    - Msg_6204d09642f7b3e2c4c1371d7db05de7  消息表（名字带账号哈希！）
    - wcdb_builtin_compression_record
    - sqlite_sequence

注意：消息表名带哈希，每个账号不同，不能硬编码。
必须从 sqlite_master 里动态找。
"""

import glob
import json
import os
import sqlite3
import sys

sys.stdout.reconfigure(encoding='utf-8')

TOOLS = r'<REPO>\scripts\wechat_pc\tools'


def find_decrypted_files():
    """找解密后的文件。工具输出到 tools/decrypted/，保持原目录结构。"""
    base = os.path.join(TOOLS, 'decrypted')
    found = {}
    if not os.path.isdir(base):
        return found
    for root, _, fs in os.walk(base):
        for f in fs:
            if f.endswith('.db'):
                rel = os.path.relpath(os.path.join(root, f), base)
                found[rel] = os.path.join(root, f)
    return found


print('=== 找解密后的文件 ===')
files = find_decrypted_files()
print('  找到 %d 个' % len(files))
for name, path in sorted(files.items())[:25]:
    print('    %-30s %s' % (name, path))

if not files:
    print()
    print('  ❌ 没找到解密文件')
    print('  检查工具的解密输出位置')
    # 列出 tools 目录
    print()
    print('=== tools 目录内容 ===')
    for root, dirs, fs in os.walk(TOOLS):
        depth = root[len(TOOLS):].count(os.sep)
        if depth > 2:
            continue
        for d in dirs[:5]:
            print('  [dir] %s' % os.path.join(root, d))
        for f in fs[:10]:
            fp = os.path.join(root, f)
            print('  %8d  %s' % (os.path.getsize(fp), fp))
    sys.exit(1)

# 找 message_0（精确匹配，避免匹配到 biz_message_0）
msg_db = None
for name, path in files.items():
    if os.path.basename(name) == 'message_0.db':
        msg_db = path
        break

if not msg_db:
    print('  ❌ 没找到 message_0')
    sys.exit(1)

print()
print('=== 分析 message_0.db ===')
print('  路径: %s' % msg_db)
print('  大小: %.1f MB' % (os.path.getsize(msg_db) / 1024 / 1024))

conn = sqlite3.connect(msg_db)
cur = conn.cursor()

# 列出所有表
cur.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table','view')")
tables = cur.fetchall()
print()
print('  表/视图 (%d 个):' % len(tables))
msg_tables = []
for name, typ in tables:
    print('    %-50s %s' % (name, typ))
    if name.startswith('Msg_'):
        msg_tables.append(name)

print()
print('=== 消息表结构 ===')
if msg_tables:
    tbl = msg_tables[0]
    cur.execute(f'PRAGMA table_info("{tbl}")')
    cols = cur.fetchall()
    print('  表: %s' % tbl)
    print('  列 (%d 个):' % len(cols))
    for cid, name, ctype, notnull, dflt, pk in cols:
        print('    %-24s %-10s%s' % (name, ctype, ' PK' if pk else ''))

    cur.execute(f'SELECT COUNT(*) FROM "{tbl}"')
    total = cur.fetchone()[0]
    print()
    print('  总消息数: %d' % total)

    if total > 0:
        print()
        print('=== 最近 5 条消息 ===')
        # 常见列名: create_time, message_content, real_sender_id, local_type
        col_names = [c[1] for c in cols]
        order_col = 'create_time' if 'create_time' in col_names else (
            'sort_seq' if 'sort_seq' in col_names else 'rowid')

        try:
            cur.execute(f'SELECT * FROM "{tbl}" ORDER BY {order_col} DESC LIMIT 5')
            rows = cur.fetchall()
            for row in rows:
                print()
                for cname, val in zip(col_names, row):
                    v = str(val)
                    if len(v) > 80:
                        v = v[:80] + '...'
                    print('    %-24s %s' % (cname, v))
                print('    ' + '-' * 50)
        except Exception as exc:  # noqa: BLE001
            print('  查询失败: %r' % exc)
else:
    print('  ❌ 没找到 Msg_* 表')

# Name2Id 映射
print()
print('=== Name2Id 映射（会话名 → id）===')
if 'Name2Id' in [t[0] for t in tables]:
    cur.execute('PRAGMA table_info(Name2Id)')
    print('  列: %r' % [c[1] for c in cur.fetchall()])
    cur.execute('SELECT * FROM Name2Id LIMIT 10')
    for row in cur.fetchall():
        print('    %r' % (row,))

conn.close()
