"""带安全校验的操作库。

这是对上一轮犯错的修正：
  之前用 `input tap 540 400` 盲点，结果点进了公众号

铁律：
  任何点击/滑动前，必须先 dump 确认当前页面
  不符合预期就拒绝执行

这样即使脚本逻辑有误，也不会在错误的页面上乱点。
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
ATTR = re.compile(r'([\w-]+)="([^"]*)"')

# 微信各页面的特征
PAGE_MARKERS = {
    'wechat_list':   ['com.tencent.mm:id/kbq'],
    'wechat_chat':   ['android.widget.EditText'],
    'wechat_sns':    ['com.tencent.mm:id/'],
    'brandservice':  ['BizFlutterTLFlutterViewActivity'],
    'not_wechat':    [],   # 由 com.tencent.mm:id/ 不存在判断
}


def su(cmd, timeout=30):
    return subprocess.run([ADB, '-s', SERIAL, 'shell', f'su -c "{cmd}"'],
                          capture_output=True, timeout=timeout,
                          encoding='utf-8', errors='replace')


def current_activity():
    """当前前台 Activity（最可靠的页面判据）。"""
    r = su('dumpsys window 2>/dev/null | grep -m1 mCurrentFocus')
    out = (r.stdout or '').strip()
    m = re.search(r'u0 ([\w.]+)/([\w.]+)', out)
    if m:
        return m.group(1), m.group(2)
    return None, None


def classify():
    """判断当前在哪一页。"""
    pkg, act = current_activity()
    if not pkg:
        return 'unknown'

    if pkg != 'com.tencent.mm':
        return 'not_wechat'

    if 'LauncherUI' in act:
        # 需要进一步看是列表还是聊天
        r = su('uiautomator dump /dev/tty 2>/dev/null')
        xml = (r.stdout or '')
        if 'android.widget.EditText' in xml:
            return 'wechat_chat'
        if 'com.tencent.mm:id/kbq' in xml:
            return 'wechat_list'
        return 'wechat_other'

    if 'BizFlutter' in act or 'brandservice' in act.lower():
        return 'brandservice'
    if 'Sns' in act or 'sns' in act.lower():
        return 'wechat_sns'

    return 'wechat_other'


def safe_tap(x, y, expect, desc=''):
    """只在预期页面点击。

    Args:
        x, y: 坐标
        expect: 期望的页面类型（字符串或列表）
        desc: 描述，用于日志

    Returns:
        bool: 是否执行了点击
    """
    expects = [expect] if isinstance(expect, str) else expect
    cur = classify()

    if cur not in expects:
        print('    ⛔ 拒绝点击：当前在 %r，期望 %r %s'
              % (cur, expects, desc))
        return False

    su(f'input tap {x} {y}')
    print('    ✓ 点击 (%d, %d) %s' % (x, y, desc))
    return True


def safe_swipe(x1, y1, x2, y2, duration, expect, desc=''):
    """只在预期页面滑动。"""
    expects = [expect] if isinstance(expect, str) else expect
    cur = classify()

    if cur not in expects:
        print('    ⛔ 拒绝滑动：当前在 %r，期望 %r %s'
              % (cur, expects, desc))
        return False

    su(f'input swipe {x1} {y1} {x2} {y2} {duration}')
    print('    ✓ 滑动 %s' % desc)
    return True


def goto_chat(chat_name_hint=None, verbose=True):
    """安全地进入聊天页。

    流程：
      1. 确认在微信
      2. 如果不在列表，按返回键回列表
      3. 在列表里找会话并点击
    """
    for _ in range(4):
        cur = classify()
        if verbose:
            print('    [state] %s' % cur)

        if cur == 'wechat_chat':
            return True

        if cur == 'wechat_list':
            # 找会话行并点击
            r = su('uiautomator dump /dev/tty 2>/dev/null')
            xml = (r.stdout or '')
            # 找第一个 kbq 的父容器
            rows = []
            parser_pos = 0
            for m in re.finditer(r'<node ([^>]+?)/?>', xml, re.S):
                a = dict(ATTR.findall(m.group(1)))
                b = re.match(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]',
                             a.get('bounds', ''))
                if not b:
                    continue
                bounds = tuple(int(v) for v in b.groups())
                if a.get('resource-id', '').endswith('/kbq'):
                    text = a.get('text', '').strip()
                    if text:
                        rows.append((bounds[1], text, a.get('clickable') == 'true'))

            if not rows:
                print('    ⛔ 列表里没找到会话行')
                return False

            # 选择目标
            target = None
            if chat_name_hint:
                target = next((r for r in rows if r[1] == chat_name_hint), None)
            if not target:
                target = rows[0]

            y = target[0]
            print('    → 点击会话 %r (y=%d)' % (target[1], y))

            # 找包含该 y 的可点击容器
            cands = []
            for m in re.finditer(r'<node ([^>]+?)/?>', xml, re.S):
                a = dict(ATTR.findall(m.group(1)))
                if a.get('clickable') != 'true':
                    continue
                b = re.match(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]',
                             a.get('bounds', ''))
                if not b:
                    continue
                bb = tuple(int(v) for v in b.groups())
                if bb[1] <= y <= bb[3] and (bb[2] - bb[0]) > 432:
                    cands.append(bb)

            if cands:
                cands.sort(key=lambda b: (b[3] - b[1]) * (b[2] - b[0]))
                bb = cands[0]
                safe_tap((bb[0] + bb[2]) // 2, (bb[1] + bb[3]) // 2,
                         'wechat_list', '→ %r' % target[1])
                time.sleep(1.5)
                continue

            print('    ⛔ 找不到可点击容器')
            return False

        # 不在列表也不在聊天 → 按返回
        if cur in ('wechat_other', 'brandservice', 'wechat_sns'):
            print('    ← 返回（从 %s）' % cur)
            su('input keyevent 4')
            time.sleep(1.0)
            continue

        if cur == 'not_wechat':
            print('    ⛔ 不在微信，启动')
            su('am start -n com.tencent.mm/.ui.LauncherUI')
            time.sleep(3.0)
            continue

    return classify() == 'wechat_chat'


if __name__ == '__main__':
    print('=== 当前状态 ===')
    pkg, act = current_activity()
    print('   Activity: %s/%s' % (pkg, act))
    print('   分类: %s' % classify())
