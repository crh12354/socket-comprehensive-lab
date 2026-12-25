"""任务三：聊天室测试（真实 socket，验证进入/群聊/离开广播与校验规则）。"""

import os
import socket
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "task3_chatroom"))

import chat_core  # noqa: E402
from chat_core import ChatClient, ChatError, ChatServer  # noqa: E402


def free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class ChatRoomTestCase(unittest.TestCase):
    def setUp(self):
        self.port = free_port()
        self.server_events = []
        self.server = ChatServer(
            host="127.0.0.1", port=self.port,
            on_event=lambda kind, **data: self.server_events.append((kind, data)),
        )
        self.server.start()
        self.addCleanup(self.server.stop)
        self._clients = []

    def _client(self, nickname):
        events = []
        client = ChatClient(nickname, on_event=lambda kind, **data: events.append((kind, data)))
        client.connect("127.0.0.1", self.port, timeout=5)
        self._clients.append(client)
        self.addCleanup(client.close)
        return client, events

    def _wait(self, predicate, timeout=8.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return True
            time.sleep(0.03)
        return False

    @staticmethod
    def _texts(events, kind):
        return [data.get("text") for k, data in events if k == kind]

    # -- 基本流程 ----------------------------------------------------------
    def test_welcome_on_join(self):
        client, events = self._client("小明")
        self.assertTrue(self._wait(lambda: any(k == "connected" for k, _ in events)), "应收到欢迎帧")
        welcome = [d for k, d in events if k == "connected"][0]
        self.assertIn("小明", welcome["text"])
        self.assertEqual(welcome["online"], 1)

    def test_enter_notification_broadcast_to_others(self):
        xiaoming, ming_events = self._client("小明")
        self.assertTrue(self._wait(lambda: any(k == "connected" for k, _ in ming_events)))
        xiaohong, hong_events = self._client("小红")
        self.assertTrue(self._wait(lambda: any(k == "connected" for k, _ in hong_events)))
        self.assertTrue(
            self._wait(lambda: "小红 进入聊天室" in self._texts(ming_events, "system")),
            "小明应看到『小红 进入聊天室』",
        )
        # 小红自己不应收到"小红 进入聊天室"的广播
        self.assertNotIn("小红 进入聊天室", self._texts(hong_events, "system"))
        # 在线人数变为 2
        online = [d.get("online") for k, d in ming_events if k == "system"]
        self.assertIn(2, online)

    def test_group_message_reaches_other_users(self):
        xiaoming, ming_events = self._client("小明")
        xiaohong, hong_events = self._client("小红")
        self.assertTrue(self._wait(lambda: any(k == "connected" for k, _ in ming_events)))
        self.assertTrue(self._wait(lambda: any(k == "connected" for k, _ in hong_events)))
        xiaohong.send_message("大家好，我是小红")
        self.assertTrue(
            self._wait(lambda: any(k == "message" for k, _ in ming_events)),
            "小明应收到群聊消息",
        )
        message = [d for k, d in ming_events if k == "message"][0]
        self.assertEqual(message["nickname"], "小红")
        self.assertEqual(message["text"], "大家好，我是小红")
        self.assertRegex(message["clock"], r"^\d{2}:\d{2}:\d{2}$")
        # 发送者自己不会收到服务器的回显（由客户端本地回显）
        time.sleep(0.3)
        self.assertEqual([d for k, d in hong_events if k == "message"], [])

        xiaoming.send_message("收到")
        self.assertTrue(
            self._wait(lambda: any(d.get("text") == "收到" for k, d in hong_events if k == "message")),
            "小红应收到小明的回复",
        )

    def test_leave_notification_broadcast_to_others(self):
        xiaoming, ming_events = self._client("小明")
        xiaohong, hong_events = self._client("小红")
        self.assertTrue(self._wait(lambda: any(k == "connected" for k, _ in ming_events)))
        self.assertTrue(self._wait(lambda: any(k == "connected" for k, _ in hong_events)))
        self.assertTrue(self._wait(lambda: "小红 进入聊天室" in self._texts(ming_events, "system")))
        xiaohong.close()
        self.assertTrue(
            self._wait(lambda: "小红 离开聊天室" in self._texts(ming_events, "system")),
            "小红离开后其他人应看到『小红 离开聊天室』",
        )

    def test_online_count_drops_after_leave(self):
        xiaoming, ming_events = self._client("小明")
        xiaohong, hong_events = self._client("小红")
        self.assertTrue(self._wait(lambda: any(k == "connected" for k, _ in ming_events)))
        self.assertTrue(self._wait(lambda: any(k == "connected" for k, _ in hong_events)))
        xiaohong.close()
        self.assertTrue(
            self._wait(lambda: any(k == "system" and d.get("online") == 1 for k, d in ming_events)),
            "小红离开后在线人数应变为 1",
        )

    def test_duplicate_nickname_rejected(self):
        xiaoming, _ = self._client("小明")
        self.assertTrue(self._wait(lambda: self.server.online == 1))
        duplicate, events = self._client("小明")
        self.assertTrue(
            self._wait(lambda: any(k == "error" for k, _ in events)),
            "重复昵称应收到错误帧",
        )
        error = [d for k, d in events if k == "error"][0]
        self.assertIn("已被占用", error["text"])
        self.assertEqual(self.server.online, 1)

    # -- 校验 --------------------------------------------------------------
    def test_empty_and_overlong_message_rejected(self):
        client, events = self._client("小明")
        self.assertTrue(self._wait(lambda: any(k == "connected" for k, _ in events)))
        with self.assertRaises(ChatError):
            client.send_message("   ")
        with self.assertRaises(ChatError):
            client.send_message("x" * 1001)
        self.assertEqual(client.send_message("x" * 1000), "x" * 1000)

    def test_nickname_validation(self):
        with self.assertRaises(ChatError):
            chat_core.normalize_nickname("  ")
        with self.assertRaises(ChatError):
            chat_core.normalize_nickname("x" * 21)
        self.assertEqual(chat_core.normalize_nickname(" 小明 "), "小明")

    def test_connect_refused(self):
        with self.assertRaises(ChatError) as ctx:
            ChatClient("小明").connect("127.0.0.1", free_port(), timeout=2)
        self.assertIn("连接失败", str(ctx.exception))

    def test_server_events_recorded(self):
        xiaoming, events = self._client("小明")
        self.assertTrue(self._wait(lambda: any(k == "connected" for k, _ in events)))
        self.assertTrue(
            self._wait(lambda: any(k == "log" and "小明 进入聊天室" in d.get("message", "")
                                   for k, d in self.server_events)),
            "服务器应记录进入日志",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
