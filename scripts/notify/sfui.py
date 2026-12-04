#!/usr/bin/env python3
"""按 resource-id 操作 SmsForwarder 的配置页。

手算坐标容易点错（我已经把 URL 输进名称框两次），
按 id 定位就没有这个问题。

用法：
  python sfui.py dump                     列出当前页所有可操作元素
  python sfui.py fill et_name PC_notify   按 id 填值
  python sfui.py tap btn_save             按 id 点击
"""

import os
import re
import subprocess
import sys
import time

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
PKG = 'cn.ppps.forwarder'
ATTR = re.compile(r'([\w-]+)="([^"]*)"')


def sh(cmd, timeout=30):
    return subprocess.run([ADB, '-s', SERIAL, 'shell', cmd],
                          capture_output=True, timeout=timeout,
                          encoding='utf-8', errors='replace')


def su(cmd, timeout=30):
    return subprocess.run([ADB, '-s', SERIAL, 'shell', f'su -c "{cmd}"'],
                          capture_output=True, timeout=timeout,
                          encoding='utf-8', errors='replace')


def nodes():
    """读当前页 UI 树，返回节点列表。"""
    su('uiautomator dump /sdcard/_sf.xml >/dev/null 2>&1')
    r = su('cat /sdcard/_sf.xml')
    xml = r.stdout or ''

    out = []
    for m in re.finditer(r'<node ([^>]+?)/?>', xml, re.S):
        a = dict(ATTR.findall(m.group(1)))
        b = re.match(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', a.get('bounds', ''))
        if not b:
            continue
        out.append({
            'rid': a.get('resource-id', '').split('/')[-1],
            'text': a.get('text', ''),
            'desc': a.get('content-desc', ''),
            'cls': a.get('class', '').split('.')[-1],
            'editable': a.get('class', '') == 'android.widget.EditText',
            'clickable': a.get('clickable') == 'true',
            'bounds': tuple(int(v) for v in b.groups()),
        })
    return out


def find(rid):
    for n in nodes():
        if n['rid'] == rid:
            return n
    return None


def center(b):
    return (b[0] + b[2]) // 2, (b[1] + b[3]) // 2


def fill(rid, value):
    """点输入框、清空、填入。每步都校验。"""
    n = find(rid)
    if not n:
        print(f'  ❌ 找不到 {rid}')
        return False

    cx, cy = center(n['bounds'])
    su(f'input tap {cx} {cy}')
    time.sleep(0.7)

    su('am broadcast -a ADB_CLEAR_TEXT')
    time.sleep(0.4)

    # 值里可能有空格或特殊字符，走 base64
    import base64
    enc = base64.b64encode(value.encode()).decode()
    su(f'am broadcast -a ADB_INPUT_B64 --es msg {enc}')
    time.sleep(0.7)

    # 校验
    n2 = find(rid)
    got = n2['text'] if n2 else ''
    ok = value in got or got == value
    print(f'  {"✅" if ok else "❌"} {rid} = {got!r}')
    return ok


def tap(rid):
    n = find(rid)
    if not n:
        print(f'  ❌ 找不到 {rid}')
        return False
    cx, cy = center(n['bounds'])
    su(f'input tap {cx} {cy}')
    print(f'  ✅ 点了 {rid} ({cx}, {cy})')
    time.sleep(0.8)
    return True


def dump():
    ns = nodes()
    print(f'共 {len(ns)} 个节点')
    print()
    print('可编辑 / 可点击：')
    for n in ns:
        if not (n['editable'] or n['clickable']):
            continue
        label = n['text'] or n['desc'] or ''
        print(f'  {n["rid"] or "(无id)":24} {n["cls"]:14} '
              f'{n["bounds"]}  {label[:30]!r}')


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1

    cmd = sys.argv[1]

    if cmd == 'dump':
        dump()
        return 0

    if cmd == 'fill':
        if len(sys.argv) < 4:
            print('用法: sfui.py fill <rid> <value>')
            return 1
        return 0 if fill(sys.argv[2], sys.argv[3]) else 1

    if cmd == 'tap':
        if len(sys.argv) < 3:
            print('用法: sfui.py tap <rid>')
            return 1
        return 0 if tap(sys.argv[2]) else 1

    print(f'未知命令: {cmd}')
    return 1


if __name__ == '__main__':
    sys.exit(main())
