#!/usr/bin/env python3
"""环境自检：告诉你现在缺什么，以及怎么补。

为什么需要这个脚本：
    skills/01-phone-hardening 里全是判据，但它是一份 11 KB 的文档。
    一个刚拿到这个包的 AI 读完之后，仍然不知道自己现在缺什么。
    所以把判据变成可执行的东西。

设计原则：
    每一项都要给出「当前状态」和「缺了怎么办」。
    不要只说「失败」，要说「失败在哪个环节、下一步做什么」。

用法：
    python scripts/check_env.py
    python scripts/check_env.py --verbose    显示通过项的细节

退出码：
    0  全部就绪
    1  有阻塞项（必须修才能用）
    2  有警告项（能跑但有风险）
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

# 结果分三档
BLOCK = 'block'      # 阻塞：不做就不能用
WARN = 'warn'        # 警告：能用但有问题
OK = 'ok'

GREEN = ''
RED = ''
YELLOW = ''
RESET = ''

if os.name != 'nt':
    GREEN = '\033[32m'
    RED = '\033[31m'
    YELLOW = '\033[33m'
    RESET = '\033[0m'


class Check:
    """一项检查的结果。"""

    def __init__(self, name):
        self.name = name
        self.level = OK
        self.detail = ''
        self.fix = ''

    def block(self, detail, fix=''):
        self.level = BLOCK
        self.detail = detail
        self.fix = fix
        return self

    def warn(self, detail, fix=''):
        self.level = WARN
        self.detail = detail
        self.fix = fix
        return self

    def ok(self, detail):
        self.level = OK
        self.detail = detail
        return self

    def mark(self):
        return {
            OK: f'{GREEN}✅{RESET}',
            WARN: f'{YELLOW}⚠ {RESET}',
            BLOCK: f'{RED}❌{RESET}',
        }[self.level]


# ---------------------------------------------------------------------------
# 各项检查
# ---------------------------------------------------------------------------

def check_python():
    c = Check('Python')
    v = sys.version_info
    if v < (3, 9):
        return c.block(f'{v.major}.{v.minor}，需要 3.9+',
                       '升级 Python')
    return c.ok(f'{v.major}.{v.minor}.{v.micro}')


def check_uiautomator2():
    c = Check('uiautomator2')
    try:
        import uiautomator2  # noqa: F401
    except ImportError:
        return c.block('未安装',
                       'python -m pip install uiautomator2')

    # ★ 别用 __version__（第六轮 BUG-07）★
    #
    # uiautomator2 3.9.0 没有 __version__ 这个属性（实测 AttributeError），
    # 于是 `getattr(..., '?')` 把自检输出打成了「已安装 ?」。
    # 自检输出是「权威信息源」—— 打印 ? 会让人以为没装上，
    # 然后去重装一个本来就装好的包。
    #
    # 正确来源是 importlib.metadata 里的分发版本（它看的是装了什么包，
    # 而不是模块里碰巧有没有那个属性）。拿不到才退回 '?'。
    try:
        from importlib.metadata import version as _dist_version
        ver = _dist_version('uiautomator2')
        return c.ok(f'已安装 {ver}')
    except Exception:  # noqa: BLE001
        return c.ok('已安装（版本号读不到）')


def check_frida():
    """可选依赖：只影响「读完整历史」那条路。

    不装不影响发消息和读消息，所以是 warn 不是 block。

    除了「装没装」，还查两件最容易出错的事（实测踩过）：
        1. 本机 frida 和手机 frida-server 版本是否一致
           → 不一致会报 ProtocolError，但报错信息不会告诉你是版本问题
        2. frida-server 有没有在跑
           → 没跑的话 spawn 会失败，报错也不直观

    这两项都是纯 adb，不需要人碰手机。
    """
    c = Check('frida（可选）')

    try:
        import frida
    except ImportError:
        return c.warn('未安装（只影响读完整历史）',
                      'python -m pip install frida pycryptodome')

    local_ver = getattr(frida, '__version__', '?')

    # 设备和序列号都没就绪，没法查手机端，只能报本机版本
    if not _device_ready()[0]:
        return c.warn(f'本机 {local_ver}，设备未就绪查不了手机端')

    serial = os.environ['FISH_PHONE_SERIAL']

    # 手机端 frida-server 版本
    out, rc = _adb(['-s', serial, 'shell',
                    'su -c "/data/local/tmp/frida-server --version"'])
    remote = out.strip().splitlines()[-1] if out.strip() else ''

    if not remote or 'No such file' in out or 'not found' in out:
        return c.warn(
            f'本机 {local_ver}，手机端没有 frida-server',
            'push frida-server 到 /data/local/tmp/ 并 chmod 755，'
            '版本要和本机一致')

    if remote != local_ver:
        return c.warn(
            f'版本不一致：本机 {local_ver} / 手机 {remote}',
            f'降到和手机一致：python -m pip install frida=={remote}'
            f'（否则 spawn 会报 ProtocolError）')

    # 版本一致了，再看有没有在跑
    ps, _ = _adb(['-s', serial, 'shell', 'ps -A'])
    if 'frida-server' not in ps:
        return c.warn(
            f'{local_ver} 两端一致，但 frida-server 没在跑',
            f'adb shell su -c "/data/local/tmp/frida-server &"')

    return c.ok(f'{local_ver}，两端一致，server 在跑')


def check_adb():
    c = Check('adb')

    env = os.environ.get('FISH_PHONE_ADB')
    if env and os.path.isfile(env):
        return c.ok(env)

    candidates = [
        os.path.expanduser(
            '~/AppData/Local/Android/Sdk/platform-tools/adb.exe'),
        r'C:\platform-tools\adb.exe',
        '/usr/bin/adb',
        '/usr/local/bin/adb',
    ]
    for p in candidates:
        if os.path.isfile(p):
            return c.ok(p)

    found = shutil.which('adb')
    if found:
        return c.ok(found)

    return c.block('找不到 adb',
                   '装 Android Platform Tools，或设 FISH_PHONE_ADB 指向 adb.exe')


def check_serial():
    c = Check('设备序列号')

    serial = os.environ.get('FISH_PHONE_SERIAL')
    if not serial:
        return c.block(
            '未配置 FISH_PHONE_SERIAL',
            'adb devices 第一列 → $env:FISH_PHONE_SERIAL = "那个值"')
    if '<' in serial or '你的' in serial:
        return c.block(
            f'还是占位符 {serial!r}',
            'adb devices 第一列 → $env:FISH_PHONE_SERIAL = "那个值"')
    return c.ok(serial)


def _resolve_adb():
    """找出 adb 的路径，找不到返回 None。

    ★ 这里和 fish_env.cmd / fish_env.ps1 必须用同一套候选列表 ★

    原来三处各写各的：fish_env 里有 `.noir` 那条、这里没有 ——
    结果「自检说没找到」但「脚本其实能找到」，两边的结论对不上。
    第八轮就撞到过这个问题（自检全绿但真机跑不了）。

    同理，列表里绝不能出现写死的用户目录
    （C:\\Users\\<某人>\\...）—— 那是别人的机器。
    用 os.path.expanduser 展开 %USERPROFILE% 才是可移植的写法。
    """
    env = os.environ.get('FISH_PHONE_ADB')
    if env and os.path.isfile(env):
        return env

    candidates = [
        r'C:\platform-tools\adb.exe',
        os.path.expanduser(
            '~/AppData/Local/Android/Sdk/platform-tools/adb.exe'),
        os.path.expanduser('~/platform-tools/adb.exe'),
        os.path.expanduser('~/.noir/tools/platform-tools/adb.exe'),
        '/usr/bin/adb',
        '/usr/local/bin/adb',
    ]
    for p in candidates:
        if os.path.isfile(p):
            return p

    return shutil.which('adb')


def _adb(args, timeout=15):
    adb = _resolve_adb()
    if not adb:
        return 'adb 不可用', -1

    # ★ 先确保 adb server 在跑（第四轮测试的发现）★
    #
    # 每次工具调用都是新进程，adb server 可能没起。而没起的时候
    # `adb devices` 会自己拉起 daemon —— 但 frida 不会，它只枚举
    # 已经在跑的 server，然后报 "device not found"。
    #
    # 所以自检必须自己把 server 拉起来，否则 frida 那一项会把
    # 「server 没起」报成「设备未就绪」，指向完全错误的方向。
    try:
        subprocess.run([adb, 'start-server'], capture_output=True,
                       timeout=20)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass

    try:
        r = subprocess.run([adb] + args, capture_output=True,
                           timeout=timeout, encoding='utf-8',
                           errors='replace')
        return (r.stdout or '') + (r.stderr or ''), r.returncode
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return f'执行失败: {exc}', -1


def check_device():
    c = Check('设备连接')

    # adb 都找不到，这一项没有意义，交给 adb 那项报错就行
    adb = _resolve_adb()
    if not adb:
        return c.warn('跳过（adb 不可用）')

    serial = os.environ.get('FISH_PHONE_SERIAL', '')
    out, rc = _adb(['devices'])

    if rc != 0:
        return c.warn('adb devices 执行失败', out.strip()[:100])

    devices = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2:
            devices.append((parts[0], parts[1]))

    if not devices:
        return c.block('没有设备',
                       '插 USB 线，手机上点「允许 USB 调试」')

    if serial:
        match = [d for d in devices if d[0] == serial]
        if not match:
            return c.block(
                f'配置的 {serial} 不在列表里（现有: '
                f'{", ".join(d[0] for d in devices)}）',
                '检查序列号是否打错，或换 USB 口')
        state = match[0][1]
        if state != 'device':
            return c.block(f'{serial} 状态是 {state}',
                           'unauthorized → 手机上点允许；offline → adb kill-server')
        return c.ok(serial)

    # 没配序列号：能自动补就自动补（只连了一台的情况）
    if len(devices) == 1:
        return c.ok(
            f'{devices[0][0]}（自动识别，只连了一台）',
            f'想固定用这台：$env:FISH_PHONE_SERIAL = "{devices[0][0]}"')

    # 多台 —— 不能替人挑，必须让人选
    names = ', '.join(d[0] for d in devices)
    return c.warn(
        f'检测到 {len(devices)} 台设备，没配 FISH_PHONE_SERIAL',
        f'挑一台：$env:FISH_PHONE_SERIAL = "<{names}> 里的某一个>"')


def _device_ready():
    """设备和序列号都就绪了吗。

    返回 (就绪, 序列号)。

    为什么需要这个：
        设备没连上时，root / 输入法 / 微信 这几项都会报「not found」，
        但那不是它们的问题。全部跳过，只让「设备连接」那一项报错。
        否则新手会看到四个错误，不知道从哪儿下手。
    """
    serial = os.environ.get('FISH_PHONE_SERIAL', '')
    if not serial or '<' in serial:
        return False, ''

    out, _ = _adb(['-s', serial, 'get-state'])
    return out.strip() == 'device', serial


def check_root():
    c = Check('root')

    if not _device_ready()[0]:
        return c.warn('跳过（设备未就绪）')

    serial = os.environ['FISH_PHONE_SERIAL']
    out, rc = _adb(['-s', serial, 'shell', 'su -c id'])
    if 'uid=0' in out:
        return c.ok('uid=0(root)')

    if 'not found' in out or 'inaccessible' in out:
        return c.block('su 不可用',
                       '手机需要 root（Magisk），且给 shell 超级用户权限')
    if 'denied' in out.lower():
        return c.block('su 被拒绝',
                       '打开 Magisk → 超级用户 → 允许 shell')
    return c.block(f'返回: {out.strip()[:60]}', '检查 root 状态')


def check_ime():
    c = Check('输入法（ADBKeyboard）')

    if not _device_ready()[0]:
        return c.warn('跳过（设备未就绪）')

    serial = os.environ['FISH_PHONE_SERIAL']
    out, _ = _adb(['-s', serial, 'shell', 'settings get secure',
                   'default_input_method'])
    current = out.strip()

    if 'adbkeyboard' in current:
        return c.ok(current)

    # 装了但没切
    pkgs, _ = _adb(['-s', serial, 'shell', 'pm list packages'])
    if 'com.android.adbkeyboard' in pkgs:
        return c.block(
            f'装了但当前是 {current}',
            'adb shell ime set com.android.adbkeyboard/.AdbIME')

    return c.block(
        f'未安装，当前是 {current}',
        '装 ADBKeyboard.apk，再 adb shell ime set com.android.adbkeyboard/.AdbIME')


def check_screen():
    c = Check('屏幕')

    if not _device_ready()[0]:
        return c.warn('跳过（设备未就绪）')

    serial = os.environ['FISH_PHONE_SERIAL']
    out, _ = _adb(['-s', serial, 'shell', 'dumpsys power'])
    m = re.search(r'mWakefulness=(\w+)', out)
    if not m:
        return c.warn('读不到屏幕状态')

    state = m.group(1)
    if state == 'Awake':
        return c.ok('Awake')

    # 必须走 su。实测：非 root shell 下 `input keyevent` 会报
    #   SecurityException: Injecting input events requires the caller
    #   to have the INJECT_EVENTS permission
    # 而 root shell 可以。所以提示里要带 su，否则照着敲会失败。
    return c.warn(
        f'{state}（dump 会返回空）',
        'adb shell su -c "input keyevent 224"   '
        '（224 = KEYCODE_WAKEUP；不加 su 会报 INJECT_EVENTS 权限错误）')


def check_wechat():
    c = Check('微信')

    if not _device_ready()[0]:
        return c.warn('跳过（设备未就绪）')

    serial = os.environ['FISH_PHONE_SERIAL']
    out, _ = _adb(['-s', serial, 'shell', 'dumpsys package com.tencent.mm'])
    if 'com.tencent.mm' not in out:
        return c.block('未安装', '装微信并登录')

    m = re.search(r'versionName=([\d.]+)', out)
    ver = m.group(1) if m else '?'

    # 验证过 8.0.80
    if ver.startswith('8.0.'):
        return c.ok(f'{ver}（本文验证过 8.0.80，同主版本）')
    return c.warn(f'{ver}（本文只在 8.0.80 上验证过）',
                  'UI 元素的 resource-id 可能变了，先跑 scripts/chain.py locate')


def check_notify_service():
    c = Check('通知服务（可选）')

    try:
        import urllib.request
        with urllib.request.urlopen(
                'http://127.0.0.1:18790/status', timeout=2) as r:
            import json
            d = json.loads(r.read().decode())
            if d.get('listening'):
                return c.ok(f'在跑，已收 {d.get("records", 0)} 条')
    except Exception:  # noqa: BLE001
        pass

    return c.warn('未运行（不影响发消息和读消息）',
                  'python scripts/notify/wechat_notify_server.py')


# ★ adb reverse 检查（第五轮 §9-7 的坑，补上前 check_env 查不出来）★
#
# 第五轮测试者的经历：watch.py 永久 NOLINK，反复重启服务、重做 reverse，
# 而 check_env.py 全绿（它只查了 18790 端口，没查 reverse 映射）。
# 链路有四段（微信→通知栏→转发器→PC），watch 只能看到最后一段；
# reverse 断了，前面三段怎么对都是白搭 —— 而它不在当时的自检里。
#
# reverse 是 adb **server 侧**的状态：
#   · server 活着（含每次工具调用各自拉起的）→ 映射一直在 ✅（12-07 实测）
#   · server 重启（kill-server / USB 重插 / 换 adb 版本）→ 映射丢了 ❌
# 所以「每次工具调用都丢」这个说法不准确：只要 server 没重启，它就在。
# 但正因为只有 server 重启才丢，现象「手机推不过来」才特别难联想到 reverse。
def check_reverse():
    c = Check('adb reverse')

    # 通知服务没在跑时，reverse 有没有都无所谓（watch 反正 NOLINK）
    svc = check_notify_service()
    if svc.level != OK:
        return c.warn('跳过（通知服务没起，reverse 暂无意义）')

    if not _device_ready()[0]:
        return c.warn('跳过（设备未就绪）')

    out, _ = _adb(['reverse', '--list'])
    if 'tcp:18790' in out:
        return c.ok('tcp:18790 → tcp:18790（通知链路可用）')

    return c.block(
        'reverse 映射缺失（通知链路会永久 NOLINK）',
        'adb reverse tcp:18790 tcp:18790   （服务在跑时，手机才能把通知 POST 过来）')


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def main():
    verbose = '--verbose' in sys.argv

    print('=' * 62)
    print('鱼的手机 · 环境自检')
    print('=' * 62)
    print()

    checks = [
        check_python(),
        check_uiautomator2(),
        check_frida(),
        check_adb(),
        check_serial(),
        check_device(),
        check_root(),
        check_ime(),
        check_screen(),
        check_wechat(),
        check_notify_service(),
        check_reverse(),
    ]

    for c in checks:
        print(f'  {c.mark()} {c.name:22} {c.detail}')
        if c.fix and (c.level != OK or verbose):
            print(f'      → {c.fix}')

    print()

    blocks = [c for c in checks if c.level == BLOCK]
    warns = [c for c in checks if c.level == WARN]

    if blocks:
        print(f'{RED}有 {len(blocks)} 项阻塞，修完才能用：{RESET}')
        for c in blocks:
            print(f'  · {c.name}：{c.fix or c.detail}')
        print()
        return 1

    if warns:
        print(f'{YELLOW}可用，但有 {len(warns)} 项警告：{RESET}')
        for c in warns:
            print(f'  · {c.name}：{c.detail}')
        print()
        print('下一步：python scripts/listen.py read <会话名>')
        return 2

    print(f'{GREEN}全部就绪。{RESET}')
    print()
    print('下一步：')
    print('  python scripts/listen.py read <会话名>       # 读一次')
    print('  python scripts/send_v12.py <会话名> "内容"   # 发一条')
    print('  python scripts/listen.py catchup <会话名>    # 向上补')
    return 0


if __name__ == '__main__':
    # ★ --print-serial：只输出探测到的序列号，供别的脚本取用 ★
    #
    # 为什么需要它：cmd 那边解析 adb devices 很不可靠（见 fish_env.cmd
    # 里的说明），所以序列号的探测放在 Python 这边 —— 这里能可靠地
    # 解析设备列表。
    #
    # 用法（其他脚本或 shell 里取序列号）：
    #     for /f "tokens=2" %%s in ('python scripts/check_env.py --print-serial') do set FISH_PHONE_SERIAL=%%s
    #
    # 输出规则（和 check_device 一致）：
    #   只有一台设备 → 打印它的序列号，退出码 0
    #   多台设备    → 打印全部（每行一个），退出码 1（调用方自己挑）
    #   没有设备    → 什么都不打印，退出码 1
    if '--print-serial' in sys.argv:
        adb = _resolve_adb()
        if not adb:
            sys.exit(1)
        # ★ 故意不走 _adb() ★
        # _adb() 会先跑 `adb start-server`（最多等 20 秒）。但探测设备
        # 列表根本不需要先起 server —— `adb devices` 自己会起。
        # 多这一次 start-server，会让「只是想知道序列号」这件事
        # 变成一个 20 秒的等待。
        try:
            r = subprocess.run([adb, 'devices'], capture_output=True,
                               timeout=15, encoding='utf-8',
                               errors='replace')
            out = r.stdout or ''
        except (OSError, subprocess.SubprocessError):
            sys.exit(1)
        devs = []
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1] == 'device':
                devs.append(parts[0])
        for d in devs:
            print(d)
        sys.exit(0 if len(devs) == 1 else 1)

    sys.exit(main())