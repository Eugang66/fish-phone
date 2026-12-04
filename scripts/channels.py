"""通道实现：把实测可用的手段接进 perception.py 的接口。

目前实现两条：

  TreeChannel        —— uiautomator2 读 UI 树（实测可用）
  RootInputChannel   —— root 的 input 命令注入（实测可用）

之所以先做这两条：它们是本机唯一被证实能工作的组合。
OCR 和视觉通道接口已留好，接进来只改实现，不动上层。

每个通道都自己处理失效：available() 返回 False 就被跳过，不算错误。
"""

from __future__ import annotations
import os

import re
import subprocess
import time
from pathlib import Path

import uiautomator2 as u2

from perception import InputChannel, Node, Rect, Screen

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


def _adb(args: list[str], timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        [ADB, '-s', SERIAL] + args,
        capture_output=True, timeout=timeout,
        encoding='utf-8', errors='replace',
    )


class TreeChannel:
    """用 uiautomator2 读界面树。

    优点：精确、便宜、resource-id 跨语言稳定。
    盲区：游戏 / Flutter / Canvas 自绘界面读不到。
    """

    name = 'tree'

    def __init__(self, serial: str = SERIAL):
        self.serial = serial
        self._dev = None

    def _device(self):
        if self._dev is None:
            self._dev = u2.connect(self.serial)
        return self._dev

    def available(self) -> bool:
        try:
            d = self._device()
            d.info  # 触发一次真实通信
            return True
        except Exception:
            return False

    def capture(self) -> Screen:
        d = self._device()
        info = d.info
        xml = d.dump_hierarchy()
        nodes = self._parse(xml)
        return Screen(
            timestamp=time.time(),
            screenshot_path=None,
            tree_xml=xml,
            nodes=nodes,
            width=info.get('displayWidth', 1080),
            height=info.get('displayHeight', 2248),
        )

    # -- 解析 ---------------------------------------------------------------

    NODE_RE = re.compile(r'<node ([^>]+?)/?>', re.S)
    ATTR_RE = re.compile(r'([\w-]+)="([^"]*)"')

    def _parse(self, xml: str) -> list[Node]:
        nodes: list[Node] = []
        for m in self.NODE_RE.finditer(xml):
            attrs = dict(self.ATTR_RE.findall(m.group(1)))
            bounds = self._parse_bounds(attrs.get('bounds', ''))
            if bounds is None:
                continue
            text = attrs.get('text', '') or attrs.get('content-desc', '')
            rid = attrs.get('resource-id', '')
            nodes.append(
                Node(
                    text=text,
                    bounds=bounds,
                    source='tree',
                    resource_id=rid,
                    class_name=attrs.get('class', ''),
                    clickable=attrs.get('clickable') == 'true',
            )
            )
        return nodes

    @staticmethod
    def _parse_bounds(s: str) -> Rect | None:
        m = re.match(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', s)
        if not m:
            return None
        l, t, r, b = (int(x) for x in m.groups())
        if r <= l or b <= t:
            return None
        return Rect(l, t, r, b)

    # -- 查找 ---------------------------------------------------------------

    def find(self, target: str) -> list[Node]:
        screen = self.capture()
        t = target.lower()
        hits = [
            n for n in screen.nodes
            if t in (n.text or '').lower() or t in (n.resource_id or '').lower()
        ]
        # 可点击的优先
        hits.sort(key=lambda n: (not n.clickable, n.bounds.top))
        return hits


class RootInputChannel:
    """root 的 input 命令注入。

    实测：无 root 的 shell 下 input tap 会返回 0 但不生效，
    所以这里强制走 su。
    """

    name = 'root'

    def __init__(self, serial: str = SERIAL):
        self.serial = serial

    def available(self) -> bool:
        r = _adb(['shell', 'su', '-c', 'id'])
        return r.returncode == 0 and 'uid=0' in (r.stdout or '')

    def _run(self, cmd: str) -> None:
        r = _adb(['shell', 'su', '-c', cmd])
        if r.returncode != 0:
            raise RuntimeError(f'input failed: {cmd} -> {r.stderr}')
        if r.stderr and 'SecurityException' in r.stderr:
            raise RuntimeError(f'inject denied: {r.stderr.strip()[:200]}')

    def tap(self, x: int, y: int) -> None:
        self._run(f'input tap {int(x)} {int(y)}')

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int) -> None:
        self._run(f'input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(ms)}')

    def type_text(self, text: str) -> None:
        # input text 只吃 ASCII；中文走剪贴板，见 type_text_cn
        if all(ord(c) < 128 for c in text):
            esc = text.replace(' ', '%s').replace("'", "\\'")
            self._run(f"input text '{esc}'")
        else:
            self.type_text_cn(text)

    def type_text_cn(self, text: str) -> None:
        """中文输入：写剪贴板 + 长按粘贴。

        用 service call clipboard 在当前 Android 版本上不可靠，
        改用 am broadcast 给一个能写剪贴板的应用；这里先退化为
        尝试用 input 的 base64 变体，失败则抛错让上层换通道。
        """
        # 先试 uiautomator2 的 set_text（如果焦点在输入框）
        try:
            d = u2.connect(self.serial)
            d.send_keys(text)
            return
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f'中文输入暂不可用: {exc!r}') from exc

    def key(self, keycode: int) -> None:
        self._run(f'input keyevent {int(keycode)}')


class U2InputChannel:
    """uiautomator2 的原生点击。

    本机实测会被 MIUI 拦（INJECT_EVENTS），但不同 ROM 上可能可用，
    所以保留为候选通道：available() 会实测一次，不可用就自动跳过。
    """

    name = 'u2'

    def __init__(self, serial: str = SERIAL):
        self.serial = serial
        self._ok: bool | None = None

    def available(self) -> bool:
        if self._ok is not None:
            return self._ok
        try:
            d = u2.connect(self.serial)
            info = d.info
            w, h = info.get('displayWidth', 0), info.get('displayHeight', 0)
            # 找一个绝对安全的位置轻点（状态栏区域，通常无副作用）
            d.click(w // 2, 5)
            self._ok = True
        except Exception:
            self._ok = False
        return self._ok

    def tap(self, x: int, y: int) -> None:
        u2.connect(self.serial).click(x, y)

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int) -> None:
        u2.connect(self.serial).swipe(x1, y1, x2, y2, duration=ms / 1000)

    def type_text(self, text: str) -> None:
        u2.connect(self.serial).send_keys(text)

    def key(self, keycode: int) -> None:
        # uiautomator2 用名字而不是 keycode 常量，这里只支持少数几个
        names = {3: 'home', 4: 'back', 187: 'recent'}
        name = names.get(keycode)
        if not name:
            raise RuntimeError(f'u2 通道不支持 keycode {keycode}')
        u2.connect(self.serial).press(name)
