"""任务二：端口扫描测试（四种并发方式各测一遍）。"""

import os
import socket
import sys
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "task2_portscan"))

import portscan_core  # noqa: E402
from portscan_core import ScanError, probe_port, scan_ports  # noqa: E402


def free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class PortScanTestCase(unittest.TestCase):
    def setUp(self):
        # 起一个真实在监听的 TCP 端口，作为"开放端口"
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(5)
        self.open_port = self.listener.getsockname()[1]
        self.addCleanup(self.listener.close)
        # 一个确定关闭的端口：申请后立即关闭
        self.closed_port = free_port()
        while self.closed_port == self.open_port:
            self.closed_port = free_port()
        self.start = max(1, min(self.open_port, self.closed_port) - 2)
        self.end = min(65535, max(self.open_port, self.closed_port) + 2)

    def test_probe_open_and_closed(self):
        self.assertTrue(probe_port("127.0.0.1", self.open_port, 0.5))
        self.assertFalse(probe_port("127.0.0.1", self.closed_port, 0.5))

    def _run_mode(self, mode):
        found = scan_ports("127.0.0.1", self.start, self.end, mode=mode, workers=4, timeout=0.3)
        self.assertIn(self.open_port, found, "%s 模式应发现开放端口" % mode)
        self.assertNotIn(self.closed_port, found, "%s 模式不应把关闭端口算成开放" % mode)
        return found

    def test_thread_mode(self):
        self._run_mode("thread")

    def test_threadpool_mode(self):
        self._run_mode("threadpool")

    def test_process_mode(self):
        self._run_mode("process")

    def test_pool_mode(self):
        self._run_mode("pool")

    def test_progress_and_found_callbacks(self):
        progress = []
        found = []
        scan_ports("127.0.0.1", self.start, self.end, mode="thread", workers=2, timeout=0.3,
                   on_found=found.append, on_progress=lambda done, total: progress.append((done, total)))
        self.assertIn(self.open_port, found)
        self.assertTrue(progress, "应有进度回调")
        self.assertEqual(progress[-1][0], progress[-1][1], "最后一次进度应到达总数")

    def test_stop_event(self):
        stop = threading.Event()
        stop.set()
        started = time.time()
        found = scan_ports("127.0.0.1", 1, 65535, mode="thread", workers=8, timeout=0.1, stop_event=stop)
        self.assertLess(time.time() - started, 5.0, "停止后应很快返回")
        self.assertIsInstance(found, list)

    def test_invalid_range(self):
        with self.assertRaises(ScanError):
            scan_ports("127.0.0.1", 100, 50)
        with self.assertRaises(ScanError):
            scan_ports("127.0.0.1", 0, 70000)

    def test_single_port_range(self):
        found = scan_ports("127.0.0.1", self.open_port, self.open_port, mode="threadpool", workers=1, timeout=0.3)
        self.assertEqual(found, [self.open_port])

    def test_empty_range_below_one(self):
        self.assertEqual(scan_ports("127.0.0.1", 0, 0, mode="thread", workers=1), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
