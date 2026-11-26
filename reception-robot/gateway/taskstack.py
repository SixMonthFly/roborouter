"""任务栈：打断时压栈，恢复时弹栈。

本模块负责：保存被打断任务的现场，且保证不会无限增长。
本模块不管：什么时候压、什么时候弹（那是 core 的编排逻辑）。

一个 frame 记的不是"要做什么"，而是"做到哪了"——恢复时从 progress 继续，
不是从头再来。
"""

from __future__ import annotations

from typing import Dict, List, Optional

MAX_DEPTH = 5


class TaskStack:
    def __init__(self, max_depth: int = MAX_DEPTH):
        self.max_depth = max_depth
        self._frames: List[Dict] = []
        self.dropped: List[Dict] = []

    def push(self, frame: Dict) -> Optional[Dict]:
        """压栈。超出深度时丢弃最老的一帧并返回它（供上层记警告）。"""
        self._frames.append(dict(frame))
        if len(self._frames) > self.max_depth:
            return self._frames.pop(0)
        return None

    def pop(self) -> Optional[Dict]:
        if not self._frames:
            return None
        return self._frames.pop()

    def peek(self) -> Optional[Dict]:
        return self._frames[-1] if self._frames else None

    def clear(self) -> None:
        self._frames.clear()

    def __len__(self) -> int:
        return len(self._frames)

    def frames(self) -> List[Dict]:
        return [dict(f) for f in self._frames]

    def snapshot(self) -> List[Dict]:
        return [
            {
                "skill": f.get("skill"),
                "conv_id": f.get("conv_id"),
                "progress": f.get("progress_at_abort", 0.0),
                "aborted_at": f.get("abort_time"),
                "resumable": bool(f.get("resume_from") is not None),
            }
            for f in self._frames
        ]
