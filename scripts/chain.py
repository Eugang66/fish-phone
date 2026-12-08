"""页面链条：用「当前位置 + 返回历史」判断你在哪。

核心思想（用户提出）：
  单页无法确认时，返回上一页，把两页一起判断。
  因为页面之间有**可复用的特征**，链条本身就是上下文。

实测得到的微信页面链条（返回键逐级）：

    level 0  桌面/其他 App        ← 看不到微信界面
    level 1  微信会话列表          ← 有「微信(n)」+ 多个时间戳，无 EditText
    level 2  微信聊天页            ← 有 EditText + bkl 消息节点
    level 3+ 通讯录/发现/我等 tab  ← 有「搜索联系人」等

链条的价值：
  1. 判断当前位置不需要猜，走一遍就知道
  2. 页面之间的差异就是判据（相邻级别特征不重叠）
  3. 返回是可逆的，代价已知（每次 110ms + 等待）

本模块提供：
  - classify(xml)      单页分类
  - chain_probe()      返回式探测：走一遍，输出链条
  - locate()           用链条确认当前位置
"""

from __future__ import annotations
import os

import re
import subprocess
import sys
import time

sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent))
sys.stdout.reconfigure(encoding='utf-8')

import uiautomator2 as u2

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


def su(cmd):
    return subprocess.run([ADB, '-s', SERIAL, 'shell', f'su -c "{cmd}"'],
                          capture_output=True, encoding='utf-8', errors='replace')


def nodes(xml):
    out = []
    for m in re.finditer(r'<node ([^>]+?)/?>', xml, re.S):
        a = dict(ATTR.findall(m.group(1)))
        b = re.match(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', a.get('bounds', ''))
        if b:
            out.append({
                'text': a.get('text', ''),
                'cls': a.get('class', ''),
                'rid': a.get('resource-id', ''),
                'bounds': tuple(int(v) for v in b.groups()),
            })
    return out


# ===========================================================================
# 单页分类：每个页面的「指纹特征」
# ===========================================================================

def classify(xml: str) -> dict:
    """判断这一页是什么。

    返回 {kind, evidence, confidence}。
    kind:
      wechat_chat      微信聊天页
      wechat_list      微信会话列表
      wechat_other     微信其他页（通讯录/发现/我）
      wechat_unknown   微信内但认不出
      not_wechat       不在微信
    """
    ns = nodes(xml)
    texts = [n['text'].strip() for n in ns if n['text'].strip()]
    has_edit = any('EditText' in n['cls'] for n in ns)
    rids = {n['rid'] for n in ns if n['rid']}
    ev = {}

    in_wechat = any('com.tencent.mm:id/' in r for r in rids)
    if not in_wechat:
        return {'kind': 'not_wechat', 'evidence': {'has_mm_id': False}, 'confidence': 0.95}

    # --- 聊天页：EditText + 消息节点 ---
    msg_nodes = [n for n in ns if n['rid'].endswith('/bkl')]
    sender_nodes = [n for n in ns if n['rid'].endswith('/brc')]
    ev['edit'] = has_edit
    ev['msg_nodes'] = len(msg_nodes)
    ev['sender_nodes'] = len(sender_nodes)

    if has_edit and (msg_nodes or sender_nodes):
        return {'kind': 'wechat_chat', 'evidence': ev, 'confidence': 0.95}
    if has_edit:
        return {'kind': 'wechat_chat', 'evidence': ev, 'confidence': 0.7}

    # --- 会话列表：有「微信(n)」标题或通话入口，无 EditText ---
    has_wx_tab = any(t == '微信' or t.startswith('微信(') for t in texts)
    ev['wx_tab'] = has_wx_tab
    # 列表页有多个会话时间戳
    stamps = [t for t in texts if re.match(r'^(上午|下午|昨天|前天|\d{1,2}:\d{2})$', t)]
    ev['time_stamps'] = len(stamps)

    if not has_edit and (has_wx_tab or len(stamps) >= 2):
        # 但如果是通讯录页，会有「搜索联系人」
        if '搜索联系人' in texts or '新的朋友' in texts:
            return {'kind': 'wechat_other', 'evidence': ev, 'confidence': 0.9}
        return {'kind': 'wechat_list', 'evidence': ev, 'confidence': 0.85}

    return {'kind': 'wechat_unknown', 'evidence': ev, 'confidence': 0.3}


def wait_stable(d, prev_xml=None, settle=0.5, tries=6) -> str:
    """等界面稳定：连续两次签名相同。

    为什么要这个：微信按返回后有退出动画，立刻 dump 拿到的是过渡态。
    我第一次实验就是这么被骗的——按了返回，读到的还是旧的聊天页。
    """
    last = None
    for _ in range(tries):
        a = d.dump_hierarchy()
        time.sleep(settle)
        b = d.dump_hierarchy()
        if a == b:
            return b
        last = b
    return last or ''


# ===========================================================================
# 链条探测：返回式定位
# ===========================================================================

def chain_probe(max_depth=4, verbose=True) -> list[dict]:
    """从当前位置一路返回，记录每一级的页面特征。

    返回的列表就是「从当前位置到微信外层」的链条。
    """
    d = u2.connect(SERIAL)
    chain = []

    xml = wait_stable(d)
    for depth in range(max_depth + 1):
        info = classify(xml)
        info['depth'] = depth
        info['xml_len'] = len(xml)
        chain.append(info)

        if verbose:
            print('  depth %d: %-16s conf=%.2f  %s' % (
                depth, info['kind'], info['confidence'],
                {k: v for k, v in info['evidence'].items() if v}))

        # 已经到微信外面了，停
        if info['kind'] == 'not_wechat':
            break

        su('input keyevent 4')
        time.sleep(0.7)
        xml = wait_stable(d)

    return chain


def goto_list(verbose=True) -> bool:
    """回到微信会话列表。

    用链条判断，而不是猜：
      如果当前是 chat → 返回一次
      如果当前是 other（通讯录等）→ 点底部「微信」tab
      已经是 list → 完成
    """
    d = u2.connect(SERIAL)

    for attempt in range(5):
        xml = wait_stable(d)
        info = classify(xml)
        if verbose:
            print('  [%d] %s (conf %.2f)' % (attempt, info['kind'], info['confidence']))

        if info['kind'] == 'wechat_list':
            return True

        if info['kind'] == 'wechat_chat':
            su('input keyevent 4')
            time.sleep(0.9)
            continue

        if info['kind'] in ('wechat_other', 'wechat_unknown'):
            # 点底部「微信」tab
            ns = nodes(xml)
            b = None
            for n in ns:
                if n['text'].startswith('微信') and n['bounds'][1] > 2000:
                    b = n['bounds']
                    break
            if b:
                su(f'input tap {(b[0]+b[2])//2} {(b[1]+b[3])//2}')
            else:
                su('input keyevent 4')
            time.sleep(0.9)
            continue

        # not_wechat：启动微信
        if verbose:
            print('  不在微信，启动')
        su('am start -n com.tencent.mm/.ui.LauncherUI')
        time.sleep(2.5)

    return False


def locate(verbose=True) -> dict:
    """定位当前在哪，返回分类结果。"""
    d = u2.connect(SERIAL)
    xml = wait_stable(d)
    info = classify(xml)
    if verbose:
        print('  当前: %s  (confidence %.2f)' % (info['kind'], info['confidence']))
        for k, v in info['evidence'].items():
            print('    %-14s %s' % (k, v))
    return info


if __name__ == '__main__':
    mode = sys.argv[1] if len(sys.argv) > 1 else 'locate'

    if mode == 'locate':
        print('=== 当前位置 ===')
        locate()

    elif mode == 'chain':
        print('=== 返回式链条探测 ===')
        chain = chain_probe()
        print()
        print('链条:')
        for c in reversed(chain):
            print('  %s ← depth %d' % (c['kind'], c['depth']))

    elif mode == 'list':
        print('=== 回到会话列表 ===')
        ok = goto_list()
        print(' 结果:', '成功' if ok else '失败')

        # ★ 失败要能被机器发现（第六轮加的）★
        #
        # 原来失败也只是打印「失败」，退出码仍然是 0 —— 标准的「看起来成功」。
        # 而 list 现在被用作「叫醒后的第一步」，如果它悄悄失败了，
        # 后面的 listen 会对着一个不可预测的页面乱试，
        # 报出来的错又是「会话名不对 / 不在前台」，指向完全错误的方向。
        #
        # 所以：打出 RESULT，失败就给非零退出码。
        print('RESULT=OK' if ok else 'RESULT=FAIL reason=cannot_reach_list')
        sys.exit(0 if ok else 1)
