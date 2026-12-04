"""⚠ 已废弃：这是 PC 端方案，最终被手机端方案取代。
   保留仅作经验参考，不要运行。见 docs/PC-端尝试与失败.md。
"""

"""量化：鱼每次回复前读 B 层的成本。

你担心的是「每次都要读一遍」太重。
先测清楚真实成本，再决定要不要优化。

测三件事：
  1. 完整流程（提取密钥 + 解密全部 19 库 + 读消息）
  2. 只解密 message 目录（跳过其他）
  3. 只读已解密的文件（不重新解密）
"""

import os
import sqlite3
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding='utf-8')

PY = r'python'
TOOL = r'<REPO>\scripts\wechat_pc\tools\wcdb_key_tool_windows.py'
TOOLS_DIR = r'<REPO>\scripts\wechat_pc\tools'
DEC = os.path.join(TOOLS_DIR, 'decrypted')
MSG_DB = os.path.join(DEC, 'message', 'message_0.db')

ACCOUNT = 'wxid_EXAMPLE_MEMBER_C'
DB_DIR = rf'<WECHAT_DATA_DIR>\{ACCOUNT}\db_storage'


def timeit(label, fn):
    t0 = time.time()
    result = fn()
    el = (time.time() - t0) * 1000
    print('  %-38s %7.0f ms' % (label, el))
    return result, el


print('#' * 66)
print('# B 层读取成本量化')
print('#' * 66)
print()

# ---------- 方案 1：完整流程 ----------
print('=== 方案 1：完整流程（密钥 + 全量解密）===')


def full_flow():
    r = subprocess.run([PY, TOOL, 'extract', '--db-dir', DB_DIR, '--decrypt'],
                       capture_output=True, encoding='utf-8', errors='replace',
                       cwd=TOOLS_DIR, timeout=180)
    return r.returncode == 0


ok1, ms1 = timeit('extract + decrypt 全部 19 库', full_flow)
print('  成功: %s' % ok1)

# ---------- 方案 2：只读已解密文件 ----------
print()
print('=== 方案 2：只读已解密的文件（不重新解密）===')


def read_only():
    conn = sqlite3.connect(f'file:{MSG_DB}?mode=ro', uri=True)
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'")
    tbl = cur.fetchone()[0]
    cur.execute(f'SELECT COUNT(*) FROM "{tbl}"')
    n = cur.fetchone()[0]
    cur.execute(f'SELECT local_id, server_id, create_time, message_content '
                f'FROM "{tbl}" ORDER BY sort_seq DESC LIMIT 50')
    rows = cur.fetchall()
    conn.close()
    return n, len(rows)


(n, k), ms2 = timeit('读 50 条消息', read_only)
print('  总消息 %d 条，取回 %d 条' % (n, k))

# ---------- 方案 3：只解密 message 目录 ----------
print()
print('=== 方案 3：只解密 message 目录 ===')
print('  （工具支持 --db-dir，指向 message 子目录）')

msg_dir = os.path.join(DB_DIR, 'message')
print('  目录: %s' % msg_dir)
print('  存在: %s' % os.path.isdir(msg_dir))


def message_only():
    r = subprocess.run([PY, TOOL, 'extract', '--db-dir', msg_dir, '--decrypt'],
                       capture_output=True, encoding='utf-8', errors='replace',
                       cwd=TOOLS_DIR, timeout=180)
    return r.returncode == 0


ok3, ms3 = timeit('extract + decrypt 仅 message', message_only)
print('  成功: %s' % ok3)

# ---------- 方案 4：文件级缓存判断 ----------
print()
print('=== 方案 4：检查数据库是否变化（避免无谓解密）===')


def check_changed():
    p = os.path.join(DB_DIR, 'message', 'message_0.db')
    st = os.stat(p)
    return st.st_mtime, st.st_size


(mt, sz), ms4 = timeit('stat message_0.db', check_changed)
print('  mtime=%s size=%d' % (
    time.strftime('%H:%M:%S', time.localtime(mt)), sz))

print()
print('=' * 66)
print('=== 结论 ===')
print()
print('  完整流程:        %6.0f ms' % ms1)
print('  只读解密文件:    %6.0f ms' % ms2)
print('  只解密 message:  %6.0f ms' % ms3)
print('  检查是否变化:    %6.0f ms' % ms4)
print()
print('  优化策略：')
print('    1. 用 mtime/size 判断数据库是否变化')
print('    2. 没变 → 直接读已解密文件（%.0f ms）' % ms2)
print('    3. 变了 → 只解密 message 目录（%.0f ms）' % ms3)
print('    4. 完整提取只在首次或工具升级时做')
