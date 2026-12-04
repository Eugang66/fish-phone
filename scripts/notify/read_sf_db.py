from pathlib import Path
#!/usr/bin/env python3
"""读 SmsForwarder 的规则和通道配置。

它把配置存在 /data/data/cn.ppps.forwarder/databases/sms_forwarder.db，
用 root 拉出来看，比在界面上一个个点更快也更准。
"""

import os
import sqlite3
import subprocess
import sys

sys.stdout.reconfigure(encoding='utf-8')

def _find_adb():
    """三级查找 adb：环境变量 → 常见位置 → PATH。"""
    import os
    import shutil

    env = os.environ.get('FISH_PHONE_ADB')
    if env and os.path.isfile(env):
        return env

    candidates = [
        os.path.expanduser('~/AppData/Local/Android/Sdk/platform-tools/adb.exe'),
        r'C:\platform-tools\adb.exe',
        '/usr/bin/adb',
        '/usr/local/bin/adb',
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c

    found = shutil.which('adb')
    if found:
        return found

    return 'adb'          # 交给 PATH，报错时是清晰的「找不到 adb」


ADB = _find_adb()
SERIAL = os.environ.get('FISH_PHONE_SERIAL', '<你的设备序列号>')

def _require_serial():
    """启动时校验设备序列号，缺了立刻给指引。

    为什么要在启动时检查：
        如果不检查，SERIAL 会是一个占位符字符串，
        报错变成 "device <你的设备序列号> not online"。
        新手会以为手机没连上，去查 USB —— 实际是没配环境变量。
        在这里拦住，错误信息直接指向该做的事。
    """
    if not SERIAL or '<' in SERIAL or '你的' in SERIAL:
        raise SystemExit(
            '\n未配置设备序列号。\n'
            '\n  1. 插上手机，运行：adb devices\n'
            '  2. 拿到第一列（形如 你的序列号）\n'
            '  3. 设置环境变量：\n'
            '       PowerShell:  $env:FISH_PHONE_SERIAL = "那个值"\n'
            '       bash:        export FISH_PHONE_SERIAL=那个值\n'
            '\n  也可以先跑 python scripts/check_env.py 看缺什么。\n'
        )


_require_serial()

# 设环境变量：$env:FISH_PHONE_SERIAL = 'adb devices 里那个'
# 或用参数传入。这里是默认值，别人拿到代码要先改这个。
REMOTE = '/data/data/cn.ppps.forwarder/databases/sms_forwarder.db'
LOCAL = str(Path(__file__).parent) + r'\_sf.db'


def su(cmd, timeout=60):
    return subprocess.run([ADB, '-s', SERIAL, 'shell', f'su -c "{cmd}"'],
                          capture_output=True, timeout=timeout,
                          encoding='utf-8', errors='replace')


def pull():
    """把数据库连同 WAL 一起拉出来。

    WAL 里有未合并的最新写入，只拉主库会读到旧状态。
    """
    for suffix in ('', '-wal', '-shm'):
        src = REMOTE + suffix
        dst = LOCAL + suffix
        su(f'cp {src} /sdcard/_sf.db{suffix} 2>/dev/null')
        subprocess.run([ADB, '-s', SERIAL, 'pull', f'/sdcard/_sf.db{suffix}', dst],
                       capture_output=True, timeout=60)
    return os.path.exists(LOCAL)


def main():
    if not pull():
        print('❌ 拉取失败')
        return 1

    conn = sqlite3.connect(LOCAL)
    cur = conn.cursor()

    cur.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
    tables = [r[0] for r in cur.fetchall()]
    print('=== 表 ===')
    for t in tables:
        try:
            cur.execute(f'SELECT COUNT(*) FROM "{t}"')
            n = cur.fetchone()[0]
        except sqlite3.Error:
            n = '?'
        print(f'  {t:30} {n} 行')

    # 规则表通常叫 TASK / Rule，通道表叫 SENDER / Channel
    for table in tables:
        low = table.lower()
        if not any(k in low for k in ('task', 'rule', 'sender', 'channel')):
            continue

        cur.execute(f'PRAGMA table_info("{table}")')
        cols = [r[1] for r in cur.fetchall()]

        cur.execute(f'SELECT * FROM "{table}"')
        rows = cur.fetchall()
        if not rows:
            continue

        print()
        print(f'=== {table}（{len(rows)} 行）===')
        for row in rows:
            print('  ---')
            for name, val in zip(cols, row):
                s = str(val)
                if s in ('', 'None'):
                    continue
                if len(s) > 200:
                    s = s[:200] + '…'
                print(f'    {name:22} = {s}')

    conn.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
