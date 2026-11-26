"""打断反射弧：不经过任何服务，本地同步判定。

本模块负责：判断"这句话是不是叫我停"、"这个人有没有资格叫我停"、"是不是抖了"。
本模块不管：停了之后做什么（那是 core 的编排）。

为什么单独一个模块：打断的取消路径绝对不能经过叶子服务，也不能等任何
异步结果。用户说"等一下"到机器人闭嘴之间，不能隔一秒。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, Optional

DEFAULT_KEYWORDS = ("等一下", "停下", "停", "等等", "先别", "别动", "先等等")


@dataclass
class Decision:
    is_stop: bool
    allowed: bool          # 这个人有没有资格打断
    debounced: bool        # 是否被去抖吃掉
    reason: str = ""

    def should_interrupt(self) -> bool:
        return self.is_stop and self.allowed and not self.debounced


class Reflex:
    def __init__(self, keywords: Optional[Iterable[str]] = None,
                 debounce_s: float = 0.8,
                 resume_window_s: float = 1.5):
        self.keywords = tuple(keywords) if keywords is not None else DEFAULT_KEYWORDS
        self.debounce_s = debounce_s
        self.resume_window_s = resume_window_s
        self._last_fire: Dict[str, float] = {}
        self.fired_count = 0
        self.suppressed_count = 0

    def is_stop(self, text: str) -> bool:
        if not text:
            return False
        normalized = text.strip()
        return any(kw in normalized for kw in self.keywords)

    def check(self, speaker: str, addressee: Optional[str], has_running: bool,
              now: float) -> Decision:
        if not has_running:
            return Decision(False, False, False, "没有正在执行的动作")

        # 只有当前被对话的那个人能打断。别人开口只是进队列，不动身体。
        if addressee is None or speaker != addressee:
            return Decision(True, False, False, "不是当前对话对象")

        last = self._last_fire.get(speaker)
        if last is not None and (now - last) < self.debounce_s:
            self.suppressed_count += 1
            return Decision(True, True, True, "去抖")

        self._last_fire[speaker] = now
        self.fired_count += 1
        return Decision(True, True, False, "ok")
