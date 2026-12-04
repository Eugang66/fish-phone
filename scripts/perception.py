"""感知层骨架：接口 + 交叉校验 + 证据落盘。

这不是实现，是**留给鱼改的底子**。

设计原则（详见 perception-layer.md）：
  1. 上层只依赖接口，不碰底层通道
  2. 每条通道独立可替换
  3. 每次操作必须带后置校验，不允许"看起来成功"
  4. 失败要显式抛错，并留下可回放的证据

目前只有骨架和校验逻辑；各通道的具体实现留空，
由鱼（或后续工作）填入，填哪个都行，接口不变。

用法：
    from perception import Perception, Action, PerceptionError

    p = Perception()
    screen = p.capture()
    nodes = p.find("发送")
    if nodes:
        result = Action().tap(nodes[0])
        if not result.ok:
            print(result.error)
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Callable, Protocol, Sequence

# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def center(self) -> tuple[int, int]:
        return ((self.left + self.right) // 2, (self.top + self.bottom) // 2)

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    def contains(self, x: int, y: int) -> bool:
        return self.left <= x <= self.right and self.top <= y <= self.bottom

    def distance_to(self, other: "Rect") -> float:
        """两个矩形中心的距离，用于交叉校验。"""
        ax, ay = self.center
        bx, by = other.center
        return ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5


@dataclass
class Node:
    """界面上的一个可定位目标。

    source 标明它从哪来，因为不同来源的可靠性和误差完全不同：
      - "tree"   : UI 树，精确，坐标是控件真实边界
      - "ocr"    : OCR，只认字，坐标是文字包围盒
      - "vision" : 视觉模型，通用但坐标是估算值，误差可能几十像素
    """

    text: str
    bounds: Rect
    source: str
    resource_id: str = ""
    class_name: str = ""
    clickable: bool = False
    confidence: float = 1.0
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["bounds"] = asdict(self.bounds)
        return d


@dataclass
class Screen:
    """某一时刻屏幕的完整快照。"""

    timestamp: float
    screenshot_path: Path | None
    tree_xml: str | None
    nodes: list[Node]
    width: int
    height: int

    def signature(self) -> str:
        """用于快速判断两次快照是否"实质相同"。

        注意：只用 UI 树签名，不用像素签名。像素会因动画/视频一直变，
        拿像素做相等判断会导致永远判定为"变了"。
        """
        h = hashlib.sha256()
        if self.tree_xml:
            # 树里带时间戳之类的动态字段很少，直接用原文
            h.update(self.tree_xml.encode("utf-8", errors="replace"))
        else:
            # 没有树时退化为节点摘要
            for n in sorted(self.nodes, key=lambda x: (x.bounds.left, x.bounds.top)):
                h.update(f"{n.text}|{n.bounds.left},{n.bounds.top}|{n.source}".encode())
        return h.hexdigest()[:16]


@dataclass
class ActionResult:
    """每个动作的结果。ok=False 时 error 必须有值。"""

    ok: bool
    channel: str
    confidence: float
    evidence: dict
    error: str | None
    elapsed_ms: int

    def __bool__(self) -> bool:
        # 让 `if result:` 能直接判断，但不鼓励这么写
        return self.ok


class PerceptionError(Exception):
    """所有通道都失败，或交叉校验不一致。带完整证据，便于复盘。"""

    def __init__(self, message: str, evidence: dict | None = None):
        super().__init__(message)
        self.evidence = evidence or {}


class AmbiguousTarget(PerceptionError):
    """多个通道指向不同位置，不允许猜测。"""


# ---------------------------------------------------------------------------
# 通道接口：实现这些 Protocol 就能被插进来
# ---------------------------------------------------------------------------


class VisionChannel(Protocol):
    """读取通道。tree / ocr / vision 都实现这个。"""

    name: str

    def available(self) -> bool:
        """这条通道现在能不能用。返回 False 会被跳过，不算失败。"""
        ...

    def capture(self) -> Screen:
        """抓一次屏幕状态。"""
        ...

    def find(self, target: str) -> list[Node]:
        """在刚才的捕获里找目标。"""
        ...


class InputChannel(Protocol):
    """动作通道。root input / u2 / accessibility 都实现这个。"""

    name: str

    def available(self) -> bool: ...

    def tap(self, x: int, y: int) -> None: ...
    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int) -> None: ...
    def type_text(self, text: str) -> None: ...
    def key(self, keycode: int) -> None: ...


# ---------------------------------------------------------------------------
# 证据落盘
# ---------------------------------------------------------------------------


class Evidence:
    """把每次操作的现场存下来，供事后回放。

    目录结构：
        <root>/<date>/<seq>_<phase>_<kind>.<ext>
        <root>/<date>/<seq>_action.json
    """

    def __init__(self, root: Path | str = Path.home() / ".fish" / "perception"):
        self.root = Path(root)
        self._seq = 0
        self._day_dir: Path | None = None

    def _dir(self) -> Path:
        day = time.strftime("%Y-%m-%d")
        if self._day_dir is None or self._day_dir.name != day:
            self._day_dir = self.root / day
            self._day_dir.mkdir(parents=True, exist_ok=True)
        return self._day_dir

    def next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def save_text(self, seq: int, phase: str, kind: str, content: str, ext="txt") -> Path:
        p = self._dir() / f"{seq:04d}_{phase}_{kind}.{ext}"
        p.write_text(content, encoding="utf-8")
        return p

    def save_bytes(self, seq: int, phase: str, kind: str, content: bytes, ext="png") -> Path:
        p = self._dir() / f"{seq:04d}_{phase}_{kind}.{ext}"
        p.write_bytes(content)
        return p

    def save_action(self, seq: int, payload: dict) -> Path:
        p = self._dir() / f"{seq:04d}_action.json"
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return p


# ---------------------------------------------------------------------------
# 感知层：组合多个读取通道，做交叉校验
# ---------------------------------------------------------------------------


class Perception:
    """读取层的统一入口。

    channels 的顺序就是优先级：先用便宜的、精确的，再用通用的。
    默认应该是 [tree, ocr, vision]，但这里不强制，由构造方决定。
    """

    def __init__(
        self,
        channels: Sequence[VisionChannel] | None = None,
        evidence: Evidence | None = None,
        cross_check_px: int = 30,
        ambiguous_px: int = 100,
    ):
        self.channels = list(channels or [])
        self.evidence = evidence or Evidence()
        self.cross_check_px = cross_check_px
        self.ambiguous_px = ambiguous_px
        self._last: Screen | None = None

    # -- 基础 ---------------------------------------------------------------

    def capture(self, preferred: str | None = None) -> Screen:
        """抓一次屏幕。preferred 可以指定优先用哪条通道。"""
        order = sorted(
            [c for c in self.channels if c.available()],
            key=lambda c: (c.name != preferred, self.channels.index(c)),
        )
        if not order:
            raise PerceptionError("没有任何可用的读取通道")

        errors = []
        for ch in order:
            try:
                screen = ch.capture()
                self._last = screen
                return screen
            except Exception as exc:  # noqa: BLE001 - 通道失败要能继续试下一条
                errors.append(f"{ch.name}: {exc}")
        raise PerceptionError("所有读取通道都失败", {"errors": errors})

    # -- 定位 ---------------------------------------------------------------

    def find(self, target: str, use: Sequence[str] | None = None) -> list[Node]:
        """按字面找目标，默认走全部通道并交叉校验。"""
        return self._find_multi(target, use)

    def find_fuzzy(self, description: str, use: Sequence[str] | None = None) -> list[Node]:
        """按自然语言描述找，只能走视觉通道。"""
        names = use or ["vision"]
        return self._find_multi(description, names)

    def _find_multi(self, target: str, use: Sequence[str] | None) -> list[Node]:
        usable = [c for c in self.channels if c.available()]
        if use is not None:
            usable = [c for c in usable if c.name in use]
        if not usable:
            raise PerceptionError(f"没有可用通道定位 {target!r}")

        hits: dict[str, list[Node]] = {}
        for ch in usable:
            try:
                found = ch.find(target)
                if found:
                    hits[ch.name] = found
            except Exception:  # noqa: BLE001
                continue

        if not hits:
            return []

        # 单通道：直接用，标中等置信度
        if len(hits) == 1:
            name, nodes = next(iter(hits.items()))
            for n in nodes:
                n.confidence = 0.7 if len(hits) == 1 else n.confidence
            return nodes

        # 多通道：交叉校验
        # 取每个通道的首选结果比较
        primary = {k: v[0] for k, v in hits.items()}
        names = list(primary)
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                a, b = primary[names[i]], primary[names[j]]
                d = a.bounds.distance_to(b.bounds)
                if d > self.ambiguous_px:
                    raise AmbiguousTarget(
                        f"通道 {names[i]} 与 {names[j]} 对 {target!r} 定位相差 {d:.0f}px",
                        {
                            "target": target,
                            "a": {names[i]: a.to_dict()},
                            "b": {names[j]: b.to_dict()},
                        },
                    )
                if d > self.cross_check_px:
                    # 有偏差但不算歧义，降置信度
                    a.confidence = min(a.confidence, 0.6)
                    b.confidence = min(b.confidence, 0.6)

        # 一致，合并去重
        merged: list[Node] = []
        for nodes in hits.values():
            for n in nodes:
                if not any(n.bounds.distance_to(m.bounds) < self.cross_check_px for m in merged):
                    n.confidence = max(n.confidence, 0.9)
                    merged.append(n)
        return merged

    # -- 状态等待 -----------------------------------------------------------

    def wait_until(
        self,
        predicate: Callable[[Screen], bool],
        timeout: float = 10.0,
        interval: float = 0.3,
    ) -> Screen:
        """等到屏幕满足条件，而不是死等时间。

        比 sleep(n) 可靠：界面快就快返回，界面卡住就超时而不是假装成功。
        """
        deadline = time.monotonic() + timeout
        last: Screen | None = None
        while time.monotonic() < deadline:
            try:
                last = self.capture()
                if predicate(last):
                    return last
            except PerceptionError:
                pass
            time.sleep(interval)
        raise PerceptionError(
            f"等待超时 {timeout}s",
            {"last_signature": last.signature() if last else None},
        )

    def wait_stable(self, settle_ms: int = 300, timeout: float = 5.0) -> Screen:
        """等界面稳定：连续两次快照签名相同。"""

        def stable(_: Screen) -> bool:
            a = self.capture()
            time.sleep(settle_ms / 1000)
            b = self.capture()
            return a.signature() == b.signature()

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if stable(None):  # type: ignore[arg-type]
                    return self.capture()
            except PerceptionError:
                pass
        raise PerceptionError("界面一直不稳定", {"timeout": timeout})


# ---------------------------------------------------------------------------
# 动作层：注入 + 后置校验
# ---------------------------------------------------------------------------


class Action:
    """动作层的统一入口。

    核心职责不是"点一下"，而是**确认点到了**。
    见 perception-layer.md 第 4.1 节：evidence 至少要有一种强证据。
    """

    def __init__(
        self,
        channels: Sequence[InputChannel] | None = None,
        perception: Perception | None = None,
        evidence: Evidence | None = None,
        settle_ms: int = 400,
    ):
        self.channels = list(channels or [])
        self.perception = perception
        self.evidence = evidence or (perception.evidence if perception else Evidence())
        self.settle_ms = settle_ms

    def _pick(self, preferred: str | None) -> InputChannel:
        usable = [c for c in self.channels if c.available()]
        if not usable:
            raise PerceptionError("没有任何可用的注入通道")
        if preferred:
            for c in usable:
                if c.name == preferred:
                    return c
        return usable[0]

    def tap(
        self,
        target: Node | tuple[int, int],
        channel: str | None = None,
        expect_change: bool = True,
    ) -> ActionResult:
        """点击，并验证效果。

        expect_change=False 用于那些本来就不改变界面的操作（比如关闭弹窗后
        界面看起来一样），此时只记录证据，不判定失败。
        """
        start = time.monotonic()
        seq = self.evidence.next_seq()

        if isinstance(target, Node):
            x, y = target.bounds.center
            target_desc = target.to_dict()
        else:
            x, y = target
            target_desc = {"point": [x, y]}

        before = None
        if self.perception is not None:
            try:
                before = self.perception.capture()
            except PerceptionError:
                before = None

        # 存点击前证据
        if before is not None and before.screenshot_path:
            self.evidence.save_text(
                seq, "a", "tree", before.tree_xml or "", "xml"
            )

        inp = self._pick(channel)
        try:
            inp.tap(x, y)
        except Exception as exc:  # noqa: BLE001
            elapsed = int((time.monotonic() - start) * 1000)
            payload = {
                "action": "tap",
                "target": target_desc,
                "point": [x, y],
                "channel": inp.name,
                "error": repr(exc),
                "ok": False,
            }
            self.evidence.save_action(seq, payload)
            return ActionResult(
                ok=False,
                channel=inp.name,
                confidence=0.0,
                evidence={"action_log": str(self.evidence.save_action(seq, payload))},
                error=f"注入失败: {exc!r}",
                elapsed_ms=elapsed,
            )

        time.sleep(self.settle_ms / 1000)

        # 后置校验
        verdict = self._verify(before, expect_change)
        elapsed = int((time.monotonic() - start) * 1000)

        payload = {
            "action": "tap",
            "target": target_desc,
            "point": [x, y],
            "channel": inp.name,
            "verdict": verdict,
            "elapsed_ms": elapsed,
        }
        log_path = self.evidence.save_action(seq, payload)

        return ActionResult(
            ok=verdict["changed"],
            channel=inp.name,
            confidence=verdict.get("confidence", 0.5),
            evidence={"action_log": str(log_path), **verdict},
            error=None if verdict["changed"] else "点击后界面无变化",
            elapsed_ms=elapsed,
        )

    def _verify(self, before: Screen | None, expect_change: bool) -> dict:
        """三重校验：树签名 / 节点数 / （可选）Activity。

        这里只实现树签名，因为它是强证据且不需要额外依赖。
        像素 diff 和 Activity 检查留给鱼按需补——补的时候注意：
        视频播放场景下像素 diff 恒为真，会误判成功。
        """
        if not expect_change:
            return {"changed": True, "reason": "expect_change=False", "confidence": 0.5}

        if self.perception is None or before is None:
            return {
                "changed": True,
                "reason": "无感知层，无法校验（不可信）",
                "confidence": 0.1,
            }

        try:
            after = self.perception.capture()
        except PerceptionError as exc:
            return {"changed": False, "reason": f"无法抓取后置状态: {exc}", "confidence": 0.0}

        sig_before = before.signature()
        sig_after = after.signature()
        changed = sig_before != sig_after

        return {
            "changed": changed,
            "reason": "树签名变化" if changed else "树签名未变",
            "signature_before": sig_before,
            "signature_after": sig_after,
            "confidence": 0.8 if changed else 0.2,
        }

    def type_text(self, text: str, channel: str | None = None) -> ActionResult:
        """输入文本。中文需要通道自己处理（剪贴板方案）。"""
        start = time.monotonic()
        seq = self.evidence.next_seq()
        inp = self._pick(channel)
        try:
            inp.type_text(text)
            ok, err = True, None
        except Exception as exc:  # noqa: BLE001
            ok, err = False, repr(exc)

        elapsed = int((time.monotonic() - start) * 1000)
        log = self.evidence.save_action(
            seq,
            {"action": "type_text", "text": text, "channel": inp.name,
             "ok": ok, "error": err},
        )
        return ActionResult(
            ok=ok,
            channel=inp.name,
            confidence=0.9 if ok else 0.0,
            evidence={"action_log": str(log)},
            error=err,
            elapsed_ms=elapsed,
        )


# ---------------------------------------------------------------------------
# 自检：确认每个通道的可用性，并打印成一张表
# ---------------------------------------------------------------------------


def selfcheck(perception: Perception, action: Action) -> dict:
    """跑一遍能力自检。

    这是鱼接手时第一个该跑的东西——系统更新、App 更新、root 丢没丢，
    都会改变结果。
    """
    report: dict = {"read": {}, "write": {}}

    for ch in perception.channels:
        try:
            ok = ch.available()
            report["read"][ch.name] = "ok" if ok else "unavailable"
        except Exception as exc:  # noqa: BLE001
            report["read"][ch.name] = f"error: {exc!r}"

    for ch in action.channels:
        try:
            ok = ch.available()
            report["write"][ch.name] = "ok" if ok else "unavailable"
        except Exception as exc:  # noqa: BLE001
            report["write"][ch.name] = f"error: {exc!r}"

    return report


if __name__ == "__main__":
    print("这是骨架，没有具体通道实现。")
    print()
    print("下一步（留给鱼或后续工作）：")
    print("  1. 实现 VisionChannel: TreeChannel / OcrChannel / VisionChannel")
    print("  2. 实现 InputChannel: RootInputChannel / U2Channel / AccessibilityChannel")
    print("  3. 跑 selfcheck() 确认哪些能用")
    print("  4. 用 Action().tap() 验证交叉校验是否按预期工作")
    print()
    print("详细设计见 perception-layer.md")
