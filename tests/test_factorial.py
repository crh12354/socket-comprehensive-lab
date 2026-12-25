"""任务一：TCP/UDP 阶乘服务测试（真实 socket，覆盖三种服务器实现）。"""

import json
import os
import socket
import sys
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "task1_factorial"))

import factorial_core  # noqa: E402
from factorial_core import FactorialError, FactorialServer, request_factorial  # noqa: E402


def free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class FactorialServerTestCase(unittest.TestCase):
    protocol = "tcp"
    impl = "thread"

    def setUp(self):
        self.port = free_port()
        self.events = []
        self.server = FactorialServer(
            protocol=self.protocol, impl=self.impl, host="127.0.0.1", port=self.port,
            on_event=lambda kind, **data: self.events.append((kind, data)),
        )
        self.server.start()
        self.addCleanup(self.server.stop)

    def test_basic_factorials(self):
        for n, expected in ((0, "1"), (1, "1"), (5, "120"), (10, "3628800"), (20, "2432902008176640000")):
            reply = request_factorial(self.protocol, "127.0.0.1", self.port, n)
            self.assertTrue(reply.get("ok"), reply)
            self.assertEqual(reply["result"], expected, "%d! 结果不对" % n)
            self.assertEqual(reply["n"], n)

    def test_negative_number_is_rejected(self):
        reply = request_factorial(self.protocol, "127.0.0.1", self.port, -3)
        self.assertFalse(reply.get("ok"))
        self.assertIn("非负", reply.get("error", ""))

    def test_non_integer_is_rejected(self):
        reply = request_factorial(self.protocol, "127.0.0.1", self.port, "abc")
        self.assertFalse(reply.get("ok"))
        self.assertIn("整数", reply.get("error", ""))

    def test_too_large_is_rejected(self):
        reply = request_factorial(self.protocol, "127.0.0.1", self.port, factorial_core.MAX_N + 1)
        self.assertFalse(reply.get("ok"))
        self.assertIn("不能超过", reply.get("error", ""))

    def test_multiple_clients(self):
        """多个客户端同时请求，服务端都能正确应答。"""
        results = {}
        errors = []

        def worker(index, n):
            try:
                results[index] = request_factorial(self.protocol, "127.0.0.1", self.port, n)
            except Exception as exc:                       # noqa: BLE001
                errors.append((index, exc))

        threads = [threading.Thread(target=worker, args=(i, n)) for i, n in enumerate((3, 4, 5, 6, 10))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(errors, [], "并发请求不应出错")
        self.assertEqual(len(results), 5)
        self.assertEqual(results[2]["result"], "120")          # 5!
        self.assertEqual(results[3]["result"], "720")          # 6!
        self.assertEqual(results[4]["result"], "3628800")      # 10!

    def test_bad_json_gets_error_reply(self):
        if self.protocol != "tcp":
            self.skipTest("只测 TCP 的文本帧")
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            sock.sendall(b"this is not json\n")
            line = sock.makefile("rb").readline()
            reply = json.loads(line.decode("utf-8"))
            self.assertFalse(reply["ok"])
            self.assertIn("JSON", reply["error"])
        finally:
            sock.close()

    def test_request_event_reported(self):
        request_factorial(self.protocol, "127.0.0.1", self.port, 7)
        deadline = time.time() + 5
        while time.time() < deadline and not any(kind == "request" for kind, _ in self.events):
            time.sleep(0.05)
        self.assertTrue(any(kind == "request" for kind, _ in self.events), "服务端应上报 request 事件")


class TcpThreadTest(FactorialServerTestCase):
    protocol = "tcp"
    impl = "thread"


class TcpProcessTest(FactorialServerTestCase):
    protocol = "tcp"
    impl = "process"


class TcpSocketserverTest(FactorialServerTestCase):
    protocol = "tcp"
    impl = "socketserver"


class UdpThreadTest(FactorialServerTestCase):
    protocol = "udp"
    impl = "thread"


class UdpProcessTest(FactorialServerTestCase):
    protocol = "udp"
    impl = "process"


class UdpSocketserverTest(FactorialServerTestCase):
    protocol = "udp"
    impl = "socketserver"


class PortInUseTestCase(unittest.TestCase):
    def test_port_in_use(self):
        port = free_port()
        first = FactorialServer(protocol="tcp", impl="thread", host="127.0.0.1", port=port)
        first.start()
        self.addCleanup(first.stop)
        second = FactorialServer(protocol="tcp", impl="thread", host="127.0.0.1", port=port)
        with self.assertRaises(FactorialError) as ctx:
            second.start()
        self.assertIn("占用", str(ctx.exception))

    def test_connect_refused(self):
        with self.assertRaises(FactorialError) as ctx:
            request_factorial("tcp", "127.0.0.1", free_port(), 5, timeout=2)
        message = str(ctx.exception)
        self.assertTrue("连接失败" in message or "连接超时" in message, message)


if __name__ == "__main__":
    unittest.main(verbosity=2)
