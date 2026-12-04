"""前置状态检查：任何操作之前，先确认"我在哪"。

这是上一轮失败的根因：
  我在拨号界面跑 benchmark，读到的 EditText 全是空，
  却把那些耗时当成微信的真实数据记录下来。

**没有状态确认的操作，所有数据都是污染的。**

这个模块提供三件事：
  1. where()     —— 当前在哪（包名 + activity + 是否聊天界面）
  2. ensure()    —— 确保在某个应用里，不在就导航过去
  3. assert_chat() —— 确保在聊天界面（有输入框 + 有发送按钮）
"""

from __future__ import annotations
import os

import re
import subprocess
import time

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
# 设环境变量：$env:FISH_PHONE_SERIAL = 'adb devices 里那个'
# 或用参数传入。这里是默认值，别人拿到代码要先改这个。

# 已知的「聊天界面」特征
CHAT_PACKAGES = {
    'com.tencent.mm': '微信',
    'com.tencent.mobileqq': 'QQ',
}

# 这些 activity 一定是列表页/首页，不是聊天页
#
# 注意：**不能**把 LauncherUI 放进来。
# 微信所有页面（会话列表、聊天、通讯录、发现）都在同一个
# com.tencent.mm.ui.LauncherUI activity 里，靠 Fragment 切换。
# 用 activity 名判断是否在聊天页，100% 误判。
#
# 判据只能用界面特征：有没有输入框、有没有发送按钮。
LAUNCHER_HINTS = (
    'activity.Home',
    'home.MainActivity',
)


def run(args, timeout=60):
    return subprocess.run([ADB, '-s', SERIAL] + args,
                          capture_output=True, timeout=timeout,
                          encoding='utf-8', errors='replace')


def sh(cmd: str) -> str:
    return (run(['shell', cmd]).stdout or '').strip()


def su(cmd: str) -> tuple[int, str]:
    r = run(['shell', f'su -c "{cmd}"'])
    return r.returncode, ((r.stdout or '') + (r.stderr or '')).strip()


def dump() -> str:
    su('uiautomator dump /data/local/tmp/u.xml')
    return run(['shell', 'cat /data/local/tmp/u.xml']).stdout or ''


def node_texts(xml: str) -> list[str]:
    return [t for t in re.findall(r'text="([^"]*)"', xml) if t.strip()]


def has_edit_text(xml: str) -> bool:
    return 'android.widget.EditText' in xml


def current_app() -> dict:
    """当前前台：包名 + activity + 窗口焦点。

    三个来源交叉确认，因为单个可能滞后：
      - dumpsys window mCurrentFocus  : 窗口焦点，最实时
      - dumpsys activity topResumed   : Activity 栈顶
      - dumpsys window mFocusedApp    : 应用级焦点
    """
    focus = sh("dumpsys window 2>/dev/null | grep -m1 'mCurrentFocus'")
    resumed = sh("dumpsys activity activities 2>/dev/null | grep -m1 'topResumedActivity'")

    pkg = ''
    act = ''
    m = re.search(r'u0 ([^/]+)/([^\s}]+)', focus)
    if m:
        pkg, act = m.group(1), m.group(2)
    else:
        m = re.search(r'u0 ([^/\s]+)/([^\s}]+)', resumed)
        if m:
            pkg, act = m.group(1), m.group(2)

    return {
        'package': pkg,
        'activity': act,
        'focus_raw': focus[:120],
        'resumed_raw': resumed[:120],
        'screen_on': 'mWakefulness=Awake' in sh('dumpsys power 2>/dev/null | grep -m1 mWakefulness='),
    }


def where() -> dict:
    """完整的位置报告。这是每一步操作前都该调的。

    判断「在不在聊天页」只依据界面特征，不依据 Activity 名。
    原因：微信 QQ 都用单 Activity + Fragment 架构，
    activity 名在整个 App 内不变，拿它判断页面是错的。

    聊天页的可靠特征（按强度）：
      1. 有 EditText（输入框）           ← 必要条件
      2. 有「发送」按钮                   ← 强证据（输入框聚焦时出现）
      3. 有一列消息气泡（连续同类节点）   ← 中等证据
    """
    app = current_app()
    xml = dump()
    edits = [m for m in re.finditer(r'<node [^>]*class="android\.widget\.EditText"[^>]*>', xml)]
    has_send = bool(re.search(r'text="发送"', xml))
    texts = node_texts(xml)

    in_chat = False
    reason = ''
    if app['package'] not in CHAT_PACKAGES:
        reason = '不在即时通讯应用内（%s）' % app['package']
    elif not edits:
        reason = '没有输入框，是列表页'
    elif has_send:
        in_chat = True
        reason = '有输入框 + 发送按钮'
    else:
        # 有输入框但没发送按钮：可能是输入框未聚焦（微信在空态隐藏发送按钮）
        # 这在聊天页是合法的，需要调用方聚焦后再确认
        in_chat = True
        reason = '有输入框（发送按钮待聚焦后出现）'

    return {
        **app,
        'app_name': CHAT_PACKAGES.get(app['package'], app['package']),
        'in_chat': in_chat,
        'reason': reason,
        'has_edit': bool(edits),
        'has_send': has_send,
        'edit_count': len(edits),
        'text_count': len(texts),
        'sample_texts': texts[:8],
        'xml_size': len(xml),
    }


def print_where(w: dict | None = None) -> dict:
    w = w or where()
    print('  包名      : %s' % w['package'])
    print('  应用      : %s' % w['app_name'])
    print('  Activity  : %s' % w['activity'])
    print('  亮屏      : %s' % w['screen_on'])
    print('  在聊天页  : %s  (%s)' % ('是' if w['in_chat'] else '否', w['reason']))
    print('  输入框    : %d 个' % w['edit_count'])
    print('  发送按钮  : %s' % ('有' if w['has_send'] else '无'))
    print('  文字节点  : %d 个' % w['text_count'])
    if w['sample_texts']:
        print('  样本文本  : %r' % (w['sample_texts'][:5],))
    return w


def ensure_chat(package: str = 'com.tencent.mm', verbose: bool = True) -> bool:
    """确保在目标应用的聊天界面。

    返回 True 表示就绪；False 表示尽力了但没成功。
    调用方应该检查返回值，不要假设。
    """
    if verbose:
        print('=== 状态检查 ===')
    w = print_where()

    if w['package'] == package and w['in_chat']:
        if verbose:
            print('  ✓ 已在聊天界面')
        return True

    # 不在目标应用：先启动
    if w['package'] != package:
        if verbose:
            print('  → 不在 %s，启动它' % package)
        su(f'am start -n {package}/.ui.LauncherUI' if package == 'com.tencent.mm'
           else f'monkey -p {package} -c android.intent.category.LAUNCHER 1')
        time.sleep(2.5)
        w = print_where()
        if w['package'] != package:
            if verbose:
                print('  ❌ 启动失败')
            return False

    # 在应用内但不在聊天页：需要点进某个会话
    # 这一步不替调用方做，因为"进哪个会话"是业务决策
    if verbose:
        print('  ⚠ 在 %s 内但不在聊天页，需要先进入目标会话' % w['app_name'])
    return False


if __name__ == '__main__':
    print('=== 当前位置 ===')
    print_where()
