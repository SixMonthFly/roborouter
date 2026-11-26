"""传输层：TCP + 换行分隔 JSON。

本模块负责：把连接建立起来、按 service_id 路由、断线就清掉。
本模块不管：消息含义（那是 schema 的事）、业务逻辑（那是 core 的事）。

为什么不用 WebSocket：本机系统 Python 没有 websockets 库，而六个不同水平的
开发者共用一个"零安装"的东西，比共用一个"更好用但要先装好"的东西更重要。
换行分隔 JSON 同样可以 `nc host port` 直接看流量。

握手：客户端连上后第一行发 {"v":1,"service_id":"leaf:navigation"}。
这是传输层握手，不属于七类业务消息。
"""

from __future__ import annotations

import asyncio
import json
from typing import Callable, Dict, Optional

from protocol.schema import Envelope, ProtocolError


class Server:
    def __init__(self, host: str, port: int,
                 on_message: Optional[Callable] = None):
        self.host = host
        self.port = port
        self.on_message = on_message
        self.clients: Dict[str, object] = {}
        self._server = None

    async def start(self) -> None:
        self._server = await asyncio.start_server(
            self._client_connected, self.host, self.port
        )

    async def _client_connected(self, reader, writer) -> None:
        service_id = None
        try:
            handshake = await reader.readline()
            if not handshake:
                return
            try:
                info = json.loads(handshake.decode("utf-8"))
                service_id = info.get("service_id")
            except ValueError:
                return
            if not service_id:
                return

            self.clients[service_id] = writer

            while True:
                line = await reader.readline()
                if not line:
                    break
                text = line.decode("utf-8").strip()
                if not text:
                    continue
                try:
                    env = Envelope.from_json(text)
                except ProtocolError as exc:
                    # 协议错误必须断开，不做静默兼容
                    print("[transport] 协议错误，断开 %s：%s" % (service_id, exc))
                    break
                if self.on_message is not None:
                    await self.on_message(service_id, env)
        except (ConnectionResetError, BrokenPipeError):
            pass
        finally:
            if service_id:
                self.clients.pop(service_id, None)
            try:
                writer.close()
            except Exception:
                pass

    def send(self, target: str, env: Envelope) -> None:
        data = (env.to_json() + "\n").encode("utf-8")
        if target == "all":
            writers = list(self.clients.values())
        else:
            writer = self.clients.get(target)
            writers = [writer] if writer is not None else []
        for writer in writers:
            try:
                writer.write(data)
            except Exception:
                pass

    def connected(self) -> list:
        return sorted(self.clients)


class Client:
    """带自动重连的客户端。叶子先起、网关后起也不会报错，起来就连上。"""

    def __init__(self, service_id: str, host: str, port: int, on_message,
                 retry_s: float = 1.0):
        self.service_id = service_id
        self.host = host
        self.port = port
        self.on_message = on_message
        self.retry_s = retry_s
        self._writer = None
        self.connected = False

    async def run(self) -> None:
        while True:
            try:
                reader, writer = await asyncio.open_connection(self.host, self.port)
                self._writer = writer
                self.connected = True
                writer.write(
                    (json.dumps(
                        {"v": 1, "service_id": self.service_id}, ensure_ascii=False
                    ) + "\n").encode("utf-8")
                )
                while True:
                    line = await reader.readline()
                    if not line:
                        break
                    text = line.decode("utf-8").strip()
                    if not text:
                        continue
                    try:
                        env = Envelope.from_json(text)
                    except ProtocolError:
                        break
                    await self.on_message(env)
            except (ConnectionRefusedError, OSError):
                pass
            finally:
                self.connected = False
                self._writer = None
            await asyncio.sleep(self.retry_s)

    def send(self, env: Envelope) -> None:
        if self._writer is None:
            return
        try:
            self._writer.write((env.to_json() + "\n").encode("utf-8"))
        except Exception:
            self._writer = None
