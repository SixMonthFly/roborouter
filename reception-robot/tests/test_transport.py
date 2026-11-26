"""传输层冒烟测试：真起一个 TCP 服务，真连上去收发。

只测"能通、能路由、坏协议会断"，不测业务。
"""

from __future__ import annotations

import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gateway.transport import Client, Server      # noqa: E402
from protocol import schema                       # noqa: E402


class TransportTest(unittest.TestCase):
    def test_roundtrip(self):
        async def run():
            received = []

            async def on_message(sid, env):
                received.append((sid, env))

            server = Server("127.0.0.1", 0, on_message)
            await server.start()
            port = server._server.sockets[0].getsockname()[1]

            client = Client("leaf:probe", "127.0.0.1", port, lambda e: None)
            task = asyncio.ensure_future(client.run())

            for _ in range(200):
                if "leaf:probe" in server.clients:
                    break
                await asyncio.sleep(0.01)

            self.assertIn("leaf:probe", server.connected())

            client.send(schema.health("leaf:probe"))
            for _ in range(200):
                if received:
                    break
                await asyncio.sleep(0.01)

            self.assertTrue(received)
            sid, env = received[0]
            self.assertEqual(sid, "leaf:probe")
            self.assertEqual(env.type, "health")

            # 网关 -> 叶子
            client_got = []
            client.on_message = lambda e: client_got.append(e) or asyncio.sleep(0)
            server.send("leaf:probe", schema.skill_cancel("k1", "user_interrupt"))
            await asyncio.sleep(0.1)

            task.cancel()
            server._server.close()

        asyncio.run(run())

    def test_bad_version_disconnects(self):
        async def run():
            server = Server("127.0.0.1", 0, lambda sid, env: asyncio.sleep(0))
            await server.start()
            port = server._server.sockets[0].getsockname()[1]

            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            import json
            writer.write((json.dumps({"v": 1, "service_id": "leaf:bad"}) + "\n").encode())
            await writer.drain()
            await asyncio.sleep(0.05)

            # v=2 必须在网关侧被拒绝并断开
            writer.write((json.dumps({"v": 2, "type": "health", "payload": {}}) + "\n").encode())
            await writer.drain()

            line = await asyncio.wait_for(reader.readline(), timeout=2.0)
            self.assertEqual(line, b"", "协议版本不符时网关应断开连接")

            writer.close()
            server._server.close()

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
