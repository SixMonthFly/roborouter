"""叶子进程的统一启动器：连网关 + 心跳 + 可选 standalone 自测。

本模块负责：把一个 Leaf 对象接到网络上跑起来。
本模块不管：叶子内部逻辑。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gateway.registry import load_registry           # noqa: E402
from gateway.transport import Client                 # noqa: E402
from leaves.base import Leaf                         # noqa: E402
from leaves.mock_leaves import LEAVES                # noqa: E402


def _load_config() -> dict:
    path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json"
    )
    with open(path, "r", encoding="utf-8") as fh:
        config = json.load(fh)
    if os.environ.get("ROBOT_PORT"):
        config["port"] = int(os.environ["ROBOT_PORT"])
    if os.environ.get("CONNECT_HOST"):
        config["connect_host"] = os.environ["CONNECT_HOST"]
    return config


async def run_leaf(leaf_cls, host: str, port: int, time_scale: float) -> None:
    registry = load_registry()
    meta = {}
    for name in registry.names():
        spec = registry.require(name)
        meta[name] = {"cancel_safe": spec.cancel_safe, "preempt_to": spec.preempt_to}

    leaf = leaf_cls(send=lambda env: None, time_scale=time_scale, skill_meta=meta)
    client = Client(leaf.service_id, host, port, leaf.on_message)
    leaf._send = client.send

    async def beat_loop():
        while True:
            await asyncio.sleep(0.5)
            leaf.beat()

    print("[%s] 目标网关 %s:%d，time_scale=%.3f"
          % (leaf.service_id, host, port, time_scale))
    await asyncio.gather(client.run(), beat_loop())


async def run_standalone(leaf_cls, script_path: str, time_scale: float) -> None:
    """不连网关，本地跑一遍自己的状态机。个人自测用。"""
    registry = load_registry()
    meta = {n: {"cancel_safe": registry.require(n).cancel_safe} for n in registry.names()}
    outbox = []
    leaf = leaf_cls(send=outbox.append, time_scale=time_scale, skill_meta=meta)

    with open(script_path, "r", encoding="utf-8") as fh:
        script = json.load(fh)

    for item in script.get("calls", []):
        from protocol import schema
        env = schema.skill_call(
            call_id=item.get("call_id", "s1"),
            conv_id="standalone",
            skill=item["skill"],
            args=item.get("args", {}),
            addressee=None,
            deadline_s=item.get("deadline_s", 120),
            leaf=leaf.name,
        )
        await leaf.on_message(env)
        if item.get("cancel_after_s") is not None:
            await asyncio.sleep(item["cancel_after_s"] * max(time_scale, 0.01))
            from protocol.schema import skill_cancel
            await leaf.on_message(skill_cancel(env.payload["call_id"], "user_interrupt"))
        await asyncio.sleep(0.05)

    await asyncio.sleep(0.2)
    print("[%s] standalone 跑完，共 %d 条反馈" % (leaf.service_id, len(outbox)))
    for env in outbox:
        print("  ", env.payload.get("state"), env.payload.get("progress"),
              env.payload.get("detail"))


def main(default_name: str) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", default=default_name)
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--time-scale", type=float, default=None)
    parser.add_argument("--standalone", default=None, metavar="SCRIPT.json")
    args = parser.parse_args()

    config = _load_config()
    host = args.host or config.get("connect_host", "127.0.0.1")
    port = args.port or int(config.get("port", 8765))
    env_scale = os.environ.get("LEAF_TIME_SCALE")
    scale = args.time_scale
    if scale is None:
        scale = float(env_scale) if env_scale else float(config.get("time_scale", 1.0))

    leaf_cls = LEAVES[args.name]

    if args.standalone:
        asyncio.run(run_standalone(leaf_cls, args.standalone, scale))
    else:
        try:
            asyncio.run(run_leaf(leaf_cls, host, port, scale))
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main("dialogue")
