"""控制台：模拟访客说话，并显示发言权 / 任务栈 / 身体状态。

本模块负责：把人的键盘输入变成 conv.utterance，把 scene.update 画出来。
本模块不管：任何业务判断——它和叶子一样，只是网关的一个客户端。

命令：
    p1: 你好              以 p1 的身份说话
    p2: 等一下            非当前对话对象叫停，应被拒绝
    leave p2              访客离开
    status                打印当前面板
    quit
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gateway.transport import Client     # noqa: E402
from protocol import schema              # noqa: E402

BOLD = "\033[1m"
DIM = "\033[2m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
RESET = "\033[0m"


def _bar(progress: float, width: int = 12) -> str:
    filled = int(round(progress * width))
    return "█" * filled + "·" * (width - filled)


class Console:
    def __init__(self, host: str, port: int):
        self.client = Client("console", host, port, self.on_message)
        self.scene = {}
        self.last_error = ""
        self._speaker = "p1"

    async def on_message(self, env) -> None:
        if env.type == schema.MSG_SCENE_UPDATE:
            self.scene = env.payload

    # ---- 渲染 ----------------------------------------------------------

    def render(self) -> str:
        s = self.scene or {}
        lines = []
        leaves = s.get("leaves") or {}
        convs = s.get("conversations") or {}
        stack = s.get("task_stack") or []

        holder = s.get("floor_owner")
        holder_name = convs.get(holder, {}).get("addressee") if holder else "—"

        waiting = [
            c["addressee"] for c in convs.values() if c.get("state") == "WANTING"
        ]

        lines.append(BOLD + "─ 发言权 ─────────────────────────────" + RESET)
        lines.append("  HOLDING : %s" % (holder_name or "—"))
        lines.append("  WANTING : %s" % (", ".join(waiting) or "—"))

        lines.append(BOLD + "─ 身体 ───────────────────────────────" + RESET)
        lines.append("  mode    : %s" % s.get("body_mode", "?"))
        lines.append("  battery : %s%%" % s.get("battery_pct", "?"))

        lines.append(BOLD + "─ 任务栈 ─────────────────────────────" + RESET)
        if stack:
            for i, frame in enumerate(stack):
                lines.append("  [%d] %-14s %s  %s" % (
                    i, frame.get("skill", "?"),
                    _bar(float(frame.get("progress") or 0)),
                    "可恢复" if frame.get("resumable") else "不可恢复",
                ))
        else:
            lines.append(DIM + "  （空）" + RESET)

        lines.append(BOLD + "─ 叶子 ───────────────────────────────" + RESET)
        for name in sorted(leaves):
            online = leaves[name]
            mark = (GREEN + "● online" + RESET) if online else (RED + "○ OFFLINE" + RESET)
            lines.append("  %-22s %s" % (name, mark))

        return "\n".join(lines)

    def _history_line(self, text: str) -> str:
        return DIM + "  > " + text + RESET

    # ---- 主循环 --------------------------------------------------------

    async def run(self) -> None:
        task = asyncio.ensure_future(self.client.run())
        loop = asyncio.get_event_loop()

        print("控制台已连接，输入 'p1: 你好' 开始。'help' 看命令。")
        await asyncio.sleep(0.3)

        while True:
            try:
                line = await loop.run_in_executor(None, sys.stdin.readline)
            except (EOFError, KeyboardInterrupt):
                break
            if not line:
                break
            line = line.strip()
            if not line:
                continue

            if line in ("quit", "exit", "q"):
                break
            if line == "help":
                print(__doc__)
                continue
            if line == "status":
                print(self.render())
                continue
            if line.startswith("leave "):
                who = line.split(None, 1)[1]
                print(DIM + "  （%s 离开）" % who + RESET)
                await asyncio.sleep(0.2)
                continue

            if ":" in line:
                who, text = line.split(":", 1)
                who = who.strip() or "p1"
                text = text.strip()
            else:
                who, text = self._speaker, line
            self._speaker = who

            if text:
                self.client.send(schema.conv_utterance(speaker_id=who, text=text))
                await asyncio.sleep(0.15)
                print(self.render())
                print(self._history_line("%s: %s" % (who, text)))

        task.cancel()
        print("控制台退出。")


def main() -> None:
    with open(os.path.join(ROOT, "config.json"), "r", encoding="utf-8") as fh:
        config = json.load(fh)
    host = os.environ.get("CONNECT_HOST") or config.get("connect_host", "127.0.0.1")
    port = int(os.environ.get("ROBOT_PORT") or config.get("port", 8788))
    try:
        asyncio.run(Console(host, port).run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
