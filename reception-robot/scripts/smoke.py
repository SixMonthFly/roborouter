"""端到端冒烟：真起 TCP 连接，走一遍"问候 + 带路 + 打断 + 恢复"。

用法（网关和五个叶子已经起来之后）：
    python3 scripts/smoke.py

不依赖任何测试框架。判据来自网关的 trace 文件——因为 skill.cancel 是
发给叶子的，控制台本来就看不到，只能从网关落盘记录里核对。
"""

from __future__ import annotations

import asyncio
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gateway.trace import Tracer          # noqa: E402
from gateway.transport import Client      # noqa: E402
from protocol import schema               # noqa: E402


def newest_trace() -> str:
    files = glob.glob(os.path.join(ROOT, "traces", "*", "*.jsonl"))
    if not files:
        return ""
    return max(files, key=os.path.getmtime)


async def main() -> int:
    with open(os.path.join(ROOT, "config.json"), "r", encoding="utf-8") as fh:
        config = json.load(fh)

    host = os.environ.get("CONNECT_HOST") or config.get("connect_host", "127.0.0.1")
    port = int(os.environ.get("ROBOT_PORT") or config.get("port", 8788))

    seen = []

    async def on_message(env):
        seen.append(env)

    client = Client("smoke", host, port, on_message)
    task = asyncio.ensure_future(client.run())

    for _ in range(100):
        if client.connected:
            break
        await asyncio.sleep(0.05)

    if not client.connected:
        print("连不上网关 %s:%d。先跑 make demo 或者 python3 -m gateway.main"
              % (host, port))
        task.cancel()
        return 1

    print("已连接 %s:%d，开始冒烟……" % (host, port))
    await asyncio.sleep(0.3)

    client.send(schema.conv_utterance(speaker_id="p1", text="你好"))
    await asyncio.sleep(1.2)

    client.send(schema.conv_utterance(speaker_id="p1", text="带我去打印间"))
    await asyncio.sleep(1.0)

    client.send(schema.conv_utterance(speaker_id="p1", text="等一下"))
    await asyncio.sleep(3.0)

    task.cancel()

    path = newest_trace()
    if not path:
        print("✗ 找不到 trace 文件")
        return 1

    counts = Tracer.summary(path)["by_type"]
    print("\n网关记录到的消息：")
    for msg_type in sorted(counts):
        print("  %-16s %d" % (msg_type, counts[msg_type]))

    ok = True

    if counts.get("conv.utterance", 0) < 3:
        print("✗ 用户发言没有全部到达网关")
        ok = False

    if counts.get("skill.cancel", 0) != 1:
        print("✗ 打断应当恰好产生 1 条 skill.cancel，实际 %d 条"
              % counts.get("skill.cancel", 0))
        ok = False
    else:
        print("✓ 打断恰好 1 条 skill.cancel")

    if counts.get("skill.call", 0) < 2:
        print("✗ 没有看到技能调度")
        ok = False

    scenes = [e for e in seen if e.type == schema.MSG_SCENE_UPDATE]
    if not scenes:
        print("✗ 没有收到 scene.update")
        ok = False
    else:
        leaves = scenes[-1].payload.get("leaves", {})
        offline = [k for k, v in leaves.items() if not v]
        if offline:
            print("✗ 有叶子离线：%s" % ", ".join(offline))
            ok = False
        else:
            print("✓ 五个叶子全部在线")

    print("\n结果：%s" % ("通过" if ok else "失败"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
