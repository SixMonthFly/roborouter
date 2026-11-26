"""网关进程入口：起 TCP 服务，把消息接到 Gateway 上。

本模块负责：进程装配与生命周期。
本模块不管：任何业务判断。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gateway.core import Gateway          # noqa: E402
from gateway.trace import Tracer          # noqa: E402
from gateway.transport import Server      # noqa: E402


def load_config() -> dict:
    with open(os.path.join(ROOT, "config.json"), "r", encoding="utf-8") as fh:
        config = json.load(fh)
    # 环境变量覆盖：同一台机器上起两个实例、或端口被占时用得上
    if os.environ.get("ROBOT_HOST"):
        config["host"] = os.environ["ROBOT_HOST"]
    if os.environ.get("ROBOT_PORT"):
        config["port"] = int(os.environ["ROBOT_PORT"])
    if os.environ.get("CONNECT_HOST"):
        config["connect_host"] = os.environ["CONNECT_HOST"]
    return config


def lan_ip() -> str:
    """取默认出口的源地址。

    用一个不会真的发包的 UDP connect 来问内核"出这张网卡用哪个源地址"，
    比解析 ifconfig 稳，也不依赖任何外部服务。

    注意：开了代理/VPN 时这里会拿到隧道地址（常见 198.18.x.x），
    那不是校园网地址。所以下面还要把各网卡的地址都列出来。
    """
    import socket

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


# 这些网段基本不可能是校园局域网：VPN 隧道、CGNAT、文档保留地址
_TUNNEL_PREFIXES = ("198.18.", "198.19.", "100.64.", "192.0.2.", "198.51.100.", "203.0.113.")


def _is_tunnel(ip: str) -> bool:
    return any(ip.startswith(prefix) for prefix in _TUNNEL_PREFIXES)


def candidate_ips() -> list:
    """列出本机所有非回环 IPv4 地址，像校园网的排前面。

    顺序很重要：这里的第一个会被打印成"其他人这样连"的示例命令。
    开了代理的机器上，默认出口往往是隧道地址，照着抄就白折腾半天。
    """
    import socket

    ips = []
    preferred = lan_ip()
    if preferred and not preferred.startswith("127."):
        ips.append(preferred)
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass

    # 隧道地址沉底，局域网地址维持原顺序
    return sorted(ips, key=lambda ip: 1 if _is_tunnel(ip) else 0)


def build(config: dict):
    """返回 (server, gateway)，供 main 与测试共用。"""
    server = Server(config.get("host", "0.0.0.0"), int(config.get("port", 8765)))
    config = dict(config)
    config["trace_root"] = os.path.join(ROOT, config.get("trace_root", "traces"))
    if "registry_path" not in config:
        config["registry_path"] = os.path.join(ROOT, "gateway", "registry.json")

    gateway = Gateway(config, send=server.send)
    server.on_message = gateway.on_message
    return server, gateway


async def main() -> None:
    config = load_config()
    server, gateway = build(config)
    await server.start()
    await gateway.start()

    print("网关已启动：监听 %s:%d" % (server.host, server.port))

    # 配置里写死了地址（比如 ZeroTier 的 10.147.106.10），它就是权威来源。
    # 只有还停在 127.0.0.1 时才去猜——猜出来的多半是校园网地址，出了校园就不通。
    advertised = config.get("connect_host", "")
    if advertised and not advertised.startswith("127."):
        print("其他人这样连：")
        print("    CONNECT_HOST=%s python3 -m leaves.<名字>.main" % advertised)
    elif server.host in ("0.0.0.0", ""):
        ips = candidate_ips()
        if not ips:
            print("没找到局域网地址，检查一下网络连接。")
        else:
            print("本机可能的地址（第一个是默认出口，通常是它）：")
            for ip in ips:
                print("    %s:%d" % (ip, server.port))
            if len(ips) > 1:
                print("如果开了代理/VPN，第一个可能是隧道地址，"
                      "选跟校园网同网段的那个。")
            print("其他人这样连：")
            print("    CONNECT_HOST=%s python3 -m leaves.<名字>.main" % ips[0])
    print("trace 目录：%s" % gateway.trace.path)
    print("技能：%s" % ", ".join(gateway.registry.names()))
    print("等待叶子接入……（Ctrl-C 退出）")

    try:
        await asyncio.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        gateway.stop()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
