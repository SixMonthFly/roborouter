"""Trace 落盘与重放。

本模块负责：把每条收发的消息写成 JSONL，并能把它读回来重放。
本模块不管：消息本身的对错。

六台机器的日志没有共同时钟就没法拼成一次会话，而"拼成一次会话"正是
可靠性指标表的测量方式。所以每条都记发送方 ts 和接收方 recv_ts。
"""

from __future__ import annotations

import json
import os
import time
import uuid
from typing import Dict, List, Optional


class Tracer:
    def __init__(self, root: str = "traces", session_id: Optional[str] = None,
                 enabled: bool = True):
        self.root = root
        self.session_id = session_id or time.strftime("%Y%m%d-%H%M%S")
        self.enabled = enabled
        self.dir = os.path.join(root, self.session_id)
        if self.enabled:
            os.makedirs(self.dir, exist_ok=True)
        self.path = os.path.join(
            self.dir, time.strftime("%Y-%m-%d") + ".jsonl"
        )

    def write(self, direction: str, service_id: str, env, recv_ts: Optional[float] = None) -> None:
        if not self.enabled:
            return
        record = {
            "direction": direction,          # "in" / "out"
            "service_id": service_id,
            "recv_ts": recv_ts if recv_ts is not None else time.time(),
            "msg": env.to_dict(),
        }
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    # ---- 读取与重放 ----------------------------------------------------

    @staticmethod
    def load(path: str) -> List[Dict]:
        records = []
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    records.append(json.loads(line))
        return records

    @staticmethod
    def utterances(path: str) -> List[Dict]:
        """从 trace 里抽出所有"用户说了什么"，按发生顺序。"""
        out = []
        for rec in Tracer.load(path):
            if rec.get("direction") != "in":
                continue
            msg = rec.get("msg") or {}
            if msg.get("type") == "conv.utterance":
                out.append(msg.get("payload") or {})
        return out

    @staticmethod
    def summary(path: str) -> Dict:
        records = Tracer.load(path)
        counts: Dict[str, int] = {}
        for rec in records:
            msg_type = (rec.get("msg") or {}).get("type", "?")
            counts[msg_type] = counts.get(msg_type, 0) + 1
        return {
            "records": len(records),
            "by_type": counts,
            "first_ts": records[0]["recv_ts"] if records else None,
            "last_ts": records[-1]["recv_ts"] if records else None,
        }

    @staticmethod
    def _signature(rec: Dict):
        """把一条 trace 压成可比对的签名。

        刻意排除三类东西：
        - 心跳与场景广播（次数随调度抖动，不承载语义）
        - progress 中间态（running 的次数取决于 tick 时机）
        - 一切 uuid（call_id、消息 id 每次都不一样）

        留下的是"谁说了什么""让谁做了什么""取消了什么"——这才是重放要比的。
        """
        msg = rec.get("msg") or {}
        msg_type = msg.get("type")
        payload = msg.get("payload") or {}
        direction = rec.get("direction")

        if msg_type == "conv.utterance":
            return (direction, msg_type, payload.get("speaker_id"), payload.get("text"))
        if msg_type == "skill.call":
            return (direction, msg_type, payload.get("skill"))
        if msg_type == "conv.speak":
            return (direction, msg_type, "speak")
        if msg_type == "skill.cancel":
            return (direction, msg_type, payload.get("reason"))
        return None

    @staticmethod
    def compare(a_path: str, b_path: str) -> Dict:
        """比较两份 trace 的语义序列。时间戳与 id 差异忽略。"""

        def sigs(path):
            out = []
            for rec in Tracer.load(path):
                sig = Tracer._signature(rec)
                if sig is not None:
                    out.append(sig)
            return out

        left = sigs(a_path)
        right = sigs(b_path)
        first_diff = None
        for i, (l, r) in enumerate(zip(left, right)):
            if l != r:
                first_diff = {"index": i, "left": l, "right": r}
                break
        return {
            "match": left == right,
            "left_len": len(left),
            "right_len": len(right),
            "first_diff": first_diff,
        }
