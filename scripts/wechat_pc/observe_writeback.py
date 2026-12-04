"""⚠ 已废弃：这是 PC 端方案，最终被手机端方案取代。
   保留仅作经验参考，不要运行。见 docs/PC-端尝试与失败.md。
"""

"""高刷屏问题的分析与方案。

问题：
  群聊刷屏时（比如 10 秒 20 条），A 层通知可能漏，
  B 层数据库有延迟（微信批量落盘），
  鱼怎么知道「这 10 秒发生了什么」？

先量化「B 层的延迟到底多大」——这决定了问题的严重性。

测试：
  让人在群里连续发消息，记录：
    t0 = 发送时刻
    t1 = 数据库 mtime 变化时刻
  差值就是 B 层的延迟。
"""

import os
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding='utf-8')

DB = r'<WECHAT_DATA_DIR>\wxid_EXAMPLE_MEMBER_C\db_storage\message\message_0.db'
WAL = DB + '-wal'

print('#' * 66)
print('# B 层写盘延迟观测')
print('#' * 66)
print()

print('=== 观察数据库文件的变化节奏 ===')
print('  监控 30 秒，记录每次变化')
print('  (让群友在这段时间发消息)')
print()

prev_main = os.path.getmtime(DB) if os.path.exists(DB) else 0
prev_wal = os.path.getmtime(WAL) if os.path.exists(WAL) else 0
prev_size = os.path.getsize(DB) if os.path.exists(DB) else 0

t_start = time.time()
changes = []

for i in range(60):   # 30 秒，每 0.5 秒查一次
    time.sleep(0.5)

    try:
        m = os.path.getmtime(DB)
        s = os.path.getsize(DB)
        w = os.path.getmtime(WAL) if os.path.exists(WAL) else 0
    except OSError:
        continue

    if m != prev_main or s != prev_size:
        el = time.time() - t_start
        changes.append(('main', el, s))
        print('  +%.1fs  main.db 变化  size=%d' % (el, s))
        prev_main = m
        prev_size = s

    if w != prev_wal and prev_wal != 0:
        el = time.time() - t_start
        changes.append(('wal', el, 0))
        print('  +%.1fs  wal 变化' % el)
        prev_wal = w

print()
print('=== 结果 ===')
print('  30 秒内变化次数: %d' % len(changes))
if changes:
    print('  变化时刻: %r' % [round(c[1], 1) for c in changes])
else:
    print('  没有变化 —— 这段时间没新消息，或者微信还没落盘')
