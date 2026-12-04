"""通用性提炼：从微信和 QQ 的实现中抽出真正可复用的部分。

这是对「通用性」的证明：
  同一个抽象，换两份页面配置，就能操作两个完全不同的 App。

设计：
    AppProfile    —— 一页数据结构声明（id、页面特征、解析规则）
    ChatDriver    —— 通用驱动，只依赖 AppProfile

对比：
    微信 86 行的适配 + QQ 61 行的适配
    通用驱动只写一次

实测依据见 BASICS.md（微信）和 BASICS_QQ.md（QQ）。
"""

from __future__ import annotations
import os

import base64
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field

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

# ===========================================================================
# 一、App 配置：换 App 只需要改这里
# ===========================================================================


@dataclass
class AppProfile:
    """一个聊天 App 的页面结构声明。"""

    name: str
    package: str                      # 包名
    launcher_intent: str              # 启动命令

    # 页面判据（id 前缀）
    id_prefix: str                    # 如 'com.tencent.mm:id/'

    # 三态判据
    chat_marker: str                  # 出现这个 id 就是聊天页
    list_markers: list[str] = field(default_factory=list)  # 出现任一就是列表页

    # 元素 id（列表页）
    row_id: str = ''                  # 会话行
    # 元素 id（聊天页）
    input_id: str = ''                # 输入框
    send_id: str = ''                 # 发送按钮
    title_id: str = ''                # 会话名标题（可为空）
    sender_id: str = ''               # 消息发送者
    msg_id: str = ''                  # 消息内容

    # 会话行解析器：content-desc → (name, preview, time)
    row_parser: str = 'fields'        # 'fields'（微信，独立节点）或 'blob'（QQ，拼接字符串）
    blob_sep: str = ', ,'             # blob 模式下字段分隔符


WECHAT = AppProfile(
    name='微信',
    package='com.tencent.mm',
    launcher_intent='com.tencent.mm/.ui.LauncherUI',
    id_prefix='com.tencent.mm:id/',
    chat_marker='android.widget.EditText',   # 微信输入框无 id，靠 class
    list_markers=['kbq'],
    row_id='kbq',
    input_id='',                             # 无 id
    send_id='',                              # 无 id，靠文字
    title_id='',                             # 自绘，读不到
    sender_id='brc',
    msg_id='bkl',
    row_parser='fields',
)

QQ = AppProfile(
    name='QQ',
    package='com.tencent.mobileqq',
    launcher_intent='com.tencent.mobileqq/.activity.SplashActivity',
    id_prefix='com.tencent.mobileqq:id/',
    chat_marker='com.tencent.mobileqq:id/input',
    list_markers=['aua', 'kbi'],
    row_id='aua',
    input_id='input',
    send_id='send_btn',
    title_id='371',
    sender_id='mjq',
    msg_id='mjn',
    row_parser='blob',
    blob_sep=', ,',
)

ALL_PROFILES = {'wechat': WECHAT, 'qq': QQ}

# ===========================================================================
# 二、通用驱动：只依赖 AppProfile
# ===========================================================================

IME_ZONE_Y = 2100
IME_MARKERS = ('ADB Keyboard', 'ADBKeyboard', '输入法', '键盘')


class ChatDriver:
    """通用聊天自动化驱动。

    这个类里的每一行代码，微信和 QQ 都在用。
    差异全部下沉到 AppProfile。
    """

    def __init__(self, profile: AppProfile):
        self.p = profile
        self._dev = None
        self.timings: dict[str, list[float]] = {}

    # ---------- 基础 ----------

    def _tick(self, k, t0):
        self.timings.setdefault(k, []).append((time.perf_counter() - t0) * 1000)

    def su(self, cmd, timeout=30):
        return subprocess.run(
            [ADB, '-s', SERIAL, 'shell', f'su -c "{cmd}"'],
            capture_output=True, timeout=timeout,
            encoding='utf-8', errors='replace')

    def dev(self):
        if self._dev is None:
            self._dev = u2.connect(SERIAL)
        return self._dev

    def ensure_awake(self) -> bool:
        r = self.su('dumpsys power 2>/dev/null | grep -m1 mWakefulness=')
        if 'Asleep' in ((r.stdout or '') + (r.stderr or '')):
            self.su('input keyevent KEYCODE_WAKEUP')
            time.sleep(0.6)
            return True
        return False

    def dump(self, retries=2) -> str:
        last = None
        for _ in range(retries + 1):
            try:
                t0 = time.perf_counter()
                x = self.dev().dump_hierarchy()
                if not x or len(x) < 200:
                    self.ensure_awake()
                    time.sleep(0.5)
                    x = self.dev().dump_hierarchy()
                self._tick('dump', t0)
                return x
            except Exception as exc:  # noqa: BLE001
                last = exc
                self.su('pkill -f uiautomator')
                time.sleep(0.8)
                self._dev = None
        raise RuntimeError('dump 失败: %r' % last)

    # ---------- 解析 ----------

    def nodes(self, xml) -> list[dict]:
        out = []
        for m in re.finditer(r'<node ([^>]+?)/?>', xml, re.S):
            a = dict(ATTR.findall(m.group(1)))
            b = re.match(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', a.get('bounds', ''))
            if b:
                out.append({
                    'text': a.get('text', ''),
                    'desc': a.get('content-desc', ''),
                    'cls': a.get('class', ''),
                    'rid': a.get('resource-id', '').split('/')[-1],
                    'clickable': a.get('clickable') == 'true',
                    'bounds': tuple(int(v) for v in b.groups()),
                })
        return out

    def by_id(self, ns, rid):
        return [n for n in ns if n['rid'] == rid]

    def classify(self, xml) -> str:
        p = self.p
        if p.id_prefix not in xml:
            return 'not_app'
        if p.chat_marker in xml:
            return 'chat'
        for mk in p.list_markers:
            if f'{p.id_prefix}{mk}' in xml:
                return 'list'
        return 'other'

    def ime_visible(self, xml) -> tuple[bool, str | None]:
        for n in self.nodes(xml):
            if n['bounds'][1] < IME_ZONE_Y:
                continue
            blob = n['text'] + n['desc']
            for mk in IME_MARKERS:
                if mk in blob:
                    return True, blob
        return False, None

    # ---------- 会话列表 ----------

    def parse_list(self, xml) -> list[dict]:
        """解析会话列表。两种模式：fields（微信）/ blob（QQ）。"""
        ns = self.nodes(xml)
        p = self.p
        rows = []

        if p.row_parser == 'blob':
            # QQ：所有信息在一个 content-desc 里
            for n in self.by_id(ns, p.row_id):
                blob = (n['desc'] or n['text']).strip()
                if not blob:
                    continue
                name, preview, stamp = blob, None, None
                parts = blob.split(p.blob_sep)
                if len(parts) >= 2:
                    name = parts[0].strip()
                    rest = p.blob_sep.join(parts[1:])
                    m = re.match(r'^(.*),([^,]+)$', rest)
                    if m:
                        preview = m.group(1).strip()
                        stamp = m.group(2).strip()
                    else:
                        preview = rest.strip()
                else:
                    name = blob.split(',')[0].strip()
                rows.append({'name': name, 'preview': preview, 'time': stamp,
                             'y': n['bounds'][1], 'bounds': n['bounds']})
        else:
            # 微信：row_id 是会话名，预览/时间在相邻节点
            heads = []
            previews = []
            times = {}
            for n in ns:
                rid, y, t = n['rid'], n['bounds'][1], n['text'].strip()
                if rid == p.row_id and t:
                    heads.append((y, t))
                elif rid == 'ht5' and t:
                    previews.append((y, t))
                elif rid == 'otg' and t:
                    times[y] = t
            heads.sort()
            for i, (y, name) in enumerate(heads):
                nxt = heads[i + 1][0] if i + 1 < len(heads) else 10 ** 9
                rows.append({
                    'name': name,
                    'preview': next((t for py, t in previews if y <= py < nxt), None),
                    'time': times.get(y),
                    'y': y,
                })
        return rows

    def click_row(self, xml, row) -> bool:
        """点会话行。优先找可点击的 row_id 本身，否则找父容器。"""
        ns = self.nodes(xml)
        p = self.p
        y = row['y']

        for n in self.by_id(ns, p.row_id):
            if n['bounds'][1] == y and n['clickable']:
                b = n['bounds']
                t0 = time.perf_counter()
                self.su(f'input tap {(b[0]+b[2])//2} {(b[1]+b[3])//2}')
                self._tick('tap', t0)
                return True

        cands = [n for n in ns if n['clickable']
                 and n['bounds'][1] <= y <= n['bounds'][3]
                 and (n['bounds'][2] - n['bounds'][0]) > 432]
        if not cands:
            return False
        cands.sort(key=lambda n: (n['bounds'][3] - n['bounds'][1]) *
                   (n['bounds'][2] - n['bounds'][0]))
        b = cands[0]['bounds']
        self.su(f'input tap {(b[0]+b[2])//2} {(b[1]+b[3])//2}')
        return True

    # ---------- 聊天页 ----------

    def chat_info(self, xml) -> dict:
        ns = self.nodes(xml)
        p = self.p

        inp = self.by_id(ns, p.input_id) if p.input_id else \
            [n for n in ns if 'EditText' in n['cls']]
        send = self.by_id(ns, p.send_id) if p.send_id else \
            [n for n in ns if n['text'].strip() == '发送']
        title = self.by_id(ns, p.title_id) if p.title_id else []

        senders = sorted((n['bounds'][1], n['text'] or n['desc'])
                         for n in self.by_id(ns, p.sender_id)
                         if (n['text'] or n['desc']).strip())
        msgs = sorted((n['bounds'][1], n['text'] or n['desc'])
                      for n in self.by_id(ns, p.msg_id)
                      if (n['text'] or n['desc']).strip())

        return {
            'title': title[0]['text'] if title else None,
            'edit': inp[0] if inp else None,
            'send': send[0] if send else None,
            'senders': [t for _, t in senders],
            'msgs': msgs,
            'input_top': inp[0]['bounds'][1] if inp else None,
        }

    @staticmethod
    def clean(s: str) -> str:
        return (s or '').replace('&#10;', '').replace('\n', '').replace('\u200b', '').strip()

    def box_text(self, xml) -> str:
        i = self.chat_info(xml)
        return self.clean(i['edit']['text']) if i['edit'] else ''

    def wait_for(self, cond, timeout=2.0, interval=0.2, wait_first=0.3):
        if wait_first > 0:
            time.sleep(wait_first)
        deadline = time.monotonic() + timeout
        last = ''
        while True:
            xml = self.dump()
            last = xml
            if cond(xml):
                return xml, True
            if time.monotonic() >= deadline:
                return last, False
            time.sleep(interval)

    # ---------- 导航 ----------

    def goto_list(self, verbose=False) -> str:
        """回到会话列表。

        这段逻辑跨 App 完全通用：
          输入法在 → 先收它（系统行为，已验证 QQ/微信一致）
          然后按返回退页面
        """
        xml = self.dump()
        k = self.classify(xml)
        if verbose:
            print('    [probe] %s' % k)
        if k == 'list':
            return xml

        if k == 'not_app':
            self.su(f'am start -n {self.p.launcher_intent}')
            xml, _ = self.wait_for(lambda x: self.classify(x) in ('list', 'chat'),
                                   timeout=8.0, wait_first=2.5)
            if self.classify(xml) == 'list':
                return xml
            k = self.classify(xml)

        if k == 'chat':
            has_ime, marker = self.ime_visible(xml)
            if has_ime:
                if verbose:
                    print('    [ime] 输入法在 (%r)，先收它' % marker)
                self.su('input keyevent 4')
                xml, ok = self.wait_for(lambda x: not self.ime_visible(x)[0],
                                        timeout=1.2, wait_first=0.45)
                if verbose:
                    print('    [ime] 收起%s' % ('成功' if ok else '失败'))
                if self.classify(xml) == 'list':
                    return xml

        for i in range(3):
            self.su('input keyevent 4')
            xml, ok = self.wait_for(lambda x: self.classify(x) == 'list',
                                    timeout=1.8, wait_first=0.35)
            k = self.classify(xml)
            if verbose:
                print('    [back %d] %s' % (i + 1, k))
            if k == 'list':
                return xml
            if k == 'not_app':
                self.su(f'am start -n {self.p.launcher_intent}')
                xml, _ = self.wait_for(lambda x: self.classify(x) == 'list',
                                       timeout=8.0, wait_first=2.5)
                if self.classify(xml) == 'list':
                    return xml
            has_ime, _ = self.ime_visible(xml)
            if has_ime:
                self.su('input keyevent 4')
                xml, _ = self.wait_for(lambda x: not self.ime_visible(x)[0],
                                       timeout=1.2, wait_first=0.45)

        return xml

    # ---------- 发送 ----------

    def send(self, target: str, msg: str, dry=False, verbose=True) -> bool:
        p = self.p
        t_all = time.perf_counter()

        def log(*a):
            if verbose:
                print(*a)

        if self.ensure_awake():
            log('  [wake] 屏幕原本休眠，已唤醒')

        log('=== 1. 回列表 ===')
        xml = self.goto_list(verbose=verbose)
        if self.classify(xml) != 'list':
            log('  ❌ 到不了列表 (%s)' % self.classify(xml))
            return False

        rows = self.parse_list(xml)
        log('  会话行 %d 个' % len(rows))
        row = next((r for r in rows if r['name'] == target), None)
        if not row:
            log('  ❌ 无精确匹配 %r，当前: %r' % (target, [r['name'] for r in rows]))
            return False
        log('  ✓ %r 预览=%r' % (row['name'], row['preview']))

        log('')
        log('=== 2. 进会话 ===')
        if not self.click_row(xml, row):
            log('  ❌ 点击失败')
            return False
        xml, _ = self.wait_for(lambda x: self.classify(x) == 'chat',
                               timeout=3.0, wait_first=1.0)
        if self.classify(xml) != 'chat':
            log('  ❌ 没进聊天页')
            return False

        info = self.chat_info(xml)
        if not info['edit']:
            log('  ❌ 没有输入框')
            return False
        log('  ✓ 标题=%r 发送者=%r' % (info['title'], info['senders'][-3:] or '(无)'))

        # 有标题就强确认（QQ 有，微信没有）
        if info['title'] and target not in info['title']:
            log('  ⚠ 标题 %r 不符，中止' % info['title'])
            return False

        log('')
        log('=== 3. 输入 ===')
        b = info['edit']['bounds']
        t0 = time.perf_counter()
        self.su(f'input tap {(b[0]+b[2])//2} {(b[1]+b[3])//2}')
        self._tick('tap', t0)
        t0 = time.perf_counter()
        self.su('am broadcast -a ADB_CLEAR_TEXT')
        self._tick('clear', t0)
        t0 = time.perf_counter()
        self.su(f'am broadcast -a ADB_INPUT_B64 --es msg '
                f'{base64.b64encode(msg.encode()).decode()}')
        self._tick('type', t0)

        xml, _ = self.wait_for(lambda x: msg in self.box_text(x),
                               timeout=2.0, wait_first=0.15)
        box = self.box_text(xml)
        if msg not in box:
            log('  ❌ 输入失败: %r' % box)
            return False
        log('  ✓ 输入: %r' % box)

        if dry:
            self.su('am broadcast -a ADB_CLEAR_TEXT')
            log('  (dry run)')
            return True

        log('')
        log('=== 4. 发送 ===')
        info = self.chat_info(xml)
        btn = info['send']
        if btn:
            bb = btn['bounds']
            t0 = time.perf_counter()
            self.su(f'input tap {(bb[0]+bb[2])//2} {(bb[1]+bb[3])//2}')
            self._tick('tap', t0)
        else:
            self.su('input keyevent 66')

        xml, _ = self.wait_for(lambda x: not self.box_text(x),
                               timeout=2.0, wait_first=0.35)

        info = self.chat_info(xml)
        box_now = self.box_text(xml)
        itop = (info['input_top'] or 2248 * 7 // 8) - 40
        in_msg = [(y, t) for y, t in info['msgs'] if msg in t and y < itop]

        log('  输入框: %r' % box_now)
        log('  消息区命中: %d' % len(in_msg))

        ok = bool(in_msg) and not box_now
        log('')
        log('%s 总耗时 %.0f ms' % ('✅ 已发送' if ok else '❌ 未确认',
                                   (time.perf_counter() - t_all) * 1000))
        return ok


# ===========================================================================
# 三、演示：同一份代码，两个 App
# ===========================================================================

if __name__ == '__main__':
    app_key = sys.argv[1] if len(sys.argv) > 1 else 'qq'
    target = sys.argv[2] if len(sys.argv) > 2 else '目标会话'
    msg = sys.argv[3] if len(sys.argv) > 3 else '通用驱动测试'
    dry = '--dry' in sys.argv

    profile = ALL_PROFILES.get(app_key)
    if not profile:
        print('可用: %r' % list(ALL_PROFILES))
        sys.exit(1)

    print('使用 App: %s' % profile.name)
    print()
    driver = ChatDriver(profile)
    ok = driver.send(target, msg, dry=dry)

    print()
    for k, v in driver.timings.items():
        print('  %-6s %6.0f ms (n=%d)' % (k, sum(v) / len(v), len(v)))
    sys.exit(0 if ok else 1)
