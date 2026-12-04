"""⚠ 已废弃：这是 PC 端方案，最终被手机端方案取代。
   保留仅作经验参考，不要运行。见 docs/PC-端尝试与失败.md。
"""

"""验证增量读取：微信收到新消息后，数据库如何变化。

这是 B 层「历史更新」机制的核心验证：
  1. 重新解密（微信在运行，数据库会变）
  2. 读消息表，对比消息数
  3. 验证能否正确识别「新增了哪些」

关键设计：记录状态基线，下次比对
"""

import json
import os
import re
import sqlite3
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding='utf-8')

PY = r'python'
TOOL = r'<REPO>\scripts\wechat_pc\tools\wcdb_key_tool_windows.py'
TOOLS_DIR = r'<REPO>\scripts\wechat_pc\tools'
DEC = os.path.join(TOOLS_DIR, 'decrypted')
DBS = os.path.join(DEC, 'message', 'message_0.db')
SESSION = os.path.join(DEC, 'session', 'session.db')
STATE_FILE = r'<REPO>\scripts\wechat_pc\msg_state.json'

ACCOUNT = 'wxid_EXAMPLE_MEMBER_C'
DB_DIR = rf'<WECHAT_DATA_DIR>\{ACCOUNT}\db_storage'


def run_decrypt():
    """重新提取密钥并解密（微信在运行，数据会变）。"""
    print('=== 重新提取 + 解密 ===')
    t0 = time.time()
    r = subprocess.run([PY, TOOL, 'extract', '--db-dir', DB_DIR, '--decrypt'],
                       capture_output=True, encoding='utf-8', errors='replace',
                       cwd=TOOLS_DIR)
    out = (r.stdout or '') + (r.stderr or '')
    el = time.time() - t0

    # 提取关键行
    for line in out.splitlines():
        if any(k in line for k in ('salts', 'OK:', '失败', '错误')):
            if 'salts' in line or '失败' in line:
                print('  %s' % line.strip()[:100])

    print('  耗时 %.1f 秒，exit=%d' % (el, r.returncode))
    return r.returncode == 0


def find_msg_table(conn):
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'")
    rows = cur.fetchall()
    return rows[0][0] if rows else None


def read_messages(db_path):
    """读所有消息，返回结构化列表。"""
    if not os.path.exists(db_path):
        return None, []

    conn = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    tbl = find_msg_table(conn)
    if not tbl:
        conn.close()
        return None, []

    cur = conn.cursor()
    cur.execute(f'''
        SELECT local_id, server_id, local_type, create_time,
               real_sender_id, message_content
        FROM "{tbl}"
        ORDER BY sort_seq ASC
    ''')
    rows = cur.fetchall()
    conn.close()

    msgs = []
    for r in rows:
        msgs.append({
            'local_id': r[0],
            'server_id': r[1],
            'type': r[2],
            'time': r[3],
            'sender_id': r[4],
            'content': (r[5] or '').replace('\n', ' | ')[:100],
        })
    return tbl, msgs


def read_name_map(db_path):
    """Name2Id: id → 名字"""
    if not os.path.exists(db_path):
        return {}
    conn = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    cur = conn.cursor()
    out = {}
    try:
        cur.execute('SELECT * FROM Name2Id')
        for i, row in enumerate(cur.fetchall()):
            out[i + 1] = row[0]
    except Exception:  # noqa: BLE001
        pass
    conn.close()
    return out


def read_sessions(db_path):
    """读会话列表。"""
    if not os.path.exists(db_path):
        return []
    conn = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    cur = conn.cursor()
    out = []
    try:
        cur.execute('''
            SELECT username, unread_count, summary, last_timestamp,
                   last_msg_sender, last_sender_display_name
            FROM SessionTable
            ORDER BY sort_timestamp DESC
        ''')
        for r in cur.fetchall():
            out.append({
                'username': r[0],
                'unread': r[1],
                'summary': (r[2] or '')[:60],
                'last_ts': r[3],
                'sender': r[5],
            })
    except Exception:  # noqa: BLE001
        pass
    conn.close()
    return out


print('#' * 66)
print('# 增量读取验证')
print('#' * 66)
print()

# ---------- 1. 重新解密 ----------
if not run_decrypt():
    print('  ⚠ 解密有错误，继续尝试读取')

# ---------- 2. 读当前状态 ----------
print()
print('=== 读取当前数据 ===')

tbl, msgs = read_messages(DBS)
names = read_name_map(DBS)
sessions = read_sessions(SESSION)

print('  消息表: %s' % tbl)
print('  消息数: %d' % len(msgs))
print('  会话数: %d' % len(sessions))
print()

print('=== 会话列表 ===')
for s in sessions[:10]:
    print('  %-30s 未读=%-2s %-40r' % (
        s['username'][:28], s['unread'], s['summary'][:38]))

print()
print('=== 消息（按时间顺序）===')
for m in msgs[-15:]:
    ts = time.strftime('%m-%d %H:%M', time.localtime(m['time'])) if m['time'] else '?'
    sender = names.get(m['sender_id'], '?')
    print('  [%s] %-22s %r' % (ts, sender[:20], m['content'][:60]))

# ---------- 3. 与上次对比 ----------
print()
print('=== 与上次对比 ===')

prev = None
if os.path.exists(STATE_FILE):
    with open(STATE_FILE, encoding='utf-8') as f:
        prev = json.load(f)
    print('  上次记录: %d 条消息, %d 个会话'
          % (prev.get('msg_count', 0), prev.get('session_count', 0)))
else:
    print('  没有上次记录，这是基线')

if prev:
    prev_ids = set(prev.get('server_ids', []))
    new_msgs = [m for m in msgs if m['server_id'] not in prev_ids]

    print()
    print('  新增消息: %d 条' % len(new_msgs))
    for m in new_msgs:
        ts = time.strftime('%m-%d %H:%M', time.localtime(m['time'])) if m['time'] else '?'
        sender = names.get(m['sender_id'], '?')
        print('    + [%s] %-18s %r' % (ts, sender[:18], m['content'][:50]))

    if not new_msgs:
        print('    (没有新消息 —— 可能微信还没同步到本地数据库)')

    # 会话变化
    prev_sessions = {s['username']: s for s in prev.get('sessions', [])}
    print()
    print('  会话变化:')
    for s in sessions:
        old = prev_sessions.get(s['username'])
        if old and old.get('summary') != s['summary']:
            print('    ~ %s' % s['username'][:28])
            print('        旧: %r' % (old.get('summary') or '')[:50])
            print('        新: %r' % s['summary'][:50])
        elif not old:
            print('    + %s (新会话)' % s['username'][:28])

# ---------- 4. 保存状态 ----------
state = {
    'timestamp': int(time.time()),
    'msg_count': len(msgs),
    'session_count': len(sessions),
    'server_ids': [m['server_id'] for m in msgs],
    'sessions': sessions,
}
with open(STATE_FILE, 'w', encoding='utf-8') as f:
    json.dump(state, f, ensure_ascii=False, indent=2)
print()
print('  状态已保存: %s' % STATE_FILE)
