"""任务三：网络聊天室（多线程服务器 + 客户端）。

协议（UTF-8 JSON，一行一帧，以 "\\n" 结束）
------------------------------------------
    客户端 -> 服务器
        {"type": "login", "nickname": "小明"}     进入聊天室（每个连接只发一次）
        {"type": "msg",   "text": "大家好"}        群聊消息
        {"type": "bye"}                            主动离开
    服务器 -> 客户端
        {"type": "welcome", "text": "欢迎 小明 加入聊天室，当前在线 2 人", "online": 2}
        {"type": "system",  "text": "小明 进入聊天室", "online": 2}      有人进出时广播给其他人
        {"type": "msg", "nickname": "小明", "clock": "12:00:01", "text": "大家好"}
        {"type": "error", "text": "..."}

广播规则
--------
    新用户进入  -> 除自己以外的在线用户收到 "xxx 进入聊天室"
    群聊消息    -> 除发送者以外的在线用户收到该消息（发送者本地回显）
    用户离开    -> 其余在线用户收到 "xxx 离开聊天室"
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time

DEFAULT_PORT = 9100
DEFAULT_NICKNAME = "用户"
MAX_NICKNAME = 20
MAX_MESSAGE = 1000
MAX_FRAME = 32 * 1024
SOCKET_TIMEOUT = 30.0


class ChatError(Exception):
    """聊天室中可预期的错误（端口占用、连接失败、昵称非法、空消息等）。"""


def clock():
    return time.strftime("%H:%M:%S")


def encode_frame(payload):
    return (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")


def normalize_nickname(name):
    text = str(name or "").strip()
    if not text:
        raise ChatError("昵称不能为空")
    if len(text) > MAX_NICKNAME:
        raise ChatError("昵称不能超过 %d 个字" % MAX_NICKNAME)
    return text


def validate_message(text):
    content = str(text or "").strip()
    if not content:
        raise ChatError("不能发送空消息")
    if len(content) > MAX_MESSAGE:
        raise ChatError("消息太长（%d 字），最多 %d 字" % (len(content), MAX_MESSAGE))
    return content


def recv_frame(reader):
    """从 BufferedReader 读取一帧，EOF 返回 None，非法 JSON 抛 ChatError。"""
    line = reader.readline(MAX_FRAME + 1)
    if not line:
        return None
    if len(line) > MAX_FRAME:
        raise ChatError("收到的数据帧过长")
    text = line.decode("utf-8", "replace").strip()
    if not text:
        return {}
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ChatError("收到的数据不是合法 JSON") from exc
    if not isinstance(payload, dict):
        raise ChatError("收到的数据帧格式错误")
    return payload


# --------------------------------------------------------------------------
# 聊天室服务器
# --------------------------------------------------------------------------
class ChatServer:
    """多线程聊天室服务器：accept 线程 + 每个客户端一个处理线程。

    事件 on_event(kind, **data)（在工作线程中触发）：
        state   字段 message
        log     字段 message
        online  字段 count    在线人数变化
    """

    def __init__(self, host="0.0.0.0", port=DEFAULT_PORT, on_event=None):
        self.host = host
        self.port = int(port)
        self.on_event = on_event or (lambda kind, **data: None)
        self._sock = None
        self._accept_thread = None
        self._clients = {}                 # conn -> {"nickname": str, "addr": str}
        self._lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._running = False

    @property
    def running(self):
        return self._running

    @property
    def online(self):
        with self._lock:
            return len(self._clients)

    def start(self):
        if self._running:
            raise ChatError("聊天室已经在运行")
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((self.host, self.port))
            sock.listen(20)
        except OSError as exc:
            sock.close()
            code = getattr(exc, "winerror", None) or exc.errno
            if code in (10048, 48):
                raise ChatError("端口 %d 已被占用，请换一个端口" % self.port) from exc
            raise ChatError("无法监听 %s:%d：%s" % (self.host, self.port, exc)) from exc
        sock.settimeout(0.5)
        self._sock = sock
        self._running = True
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._accept_thread.start()
        self.on_event("state", message="聊天室已启动，监听 %s:%d" % (self.host, self.port))

    def stop(self):
        if not self._running:
            return
        self._running = False
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        with self._lock:
            clients = list(self._clients.items())
            self._clients.clear()
        for conn, info in clients:
            try:
                with self._send_lock:
                    conn.sendall(encode_frame({"type": "system", "text": "服务器已关闭"}))
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass
        if self._accept_thread is not None and self._accept_thread is not threading.current_thread():
            self._accept_thread.join(timeout=2.0)
            self._accept_thread = None
        self.on_event("online", count=0)
        self.on_event("state", message="聊天室已停止")

    # -- 内部 --------------------------------------------------------------
    def _accept_loop(self):
        while self._running and self._sock is not None:
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._serve_client, args=(conn, addr), daemon=True).start()

    def _serve_client(self, conn, addr):
        conn.settimeout(SOCKET_TIMEOUT)
        addr_text = "%s:%d" % (addr[0], addr[1])
        nickname = None
        reader = None
        try:
            reader = conn.makefile("rb")
            while self._running:
                frame = recv_frame(reader)
                if frame is None:
                    break
                kind = frame.get("type")
                if kind == "login":
                    nickname = self._handle_login(conn, addr_text, frame)
                elif kind == "msg":
                    self._handle_message(conn, nickname, frame)
                elif kind == "bye":
                    break
        except ChatError as exc:
            self._send(conn, {"type": "error", "text": str(exc)})
        except OSError:
            pass
        finally:
            if reader is not None:
                try:
                    reader.close()
                except OSError:
                    pass
            self._drop_client(conn, nickname)
            self.on_event("log", message="与 %s 的连接已关闭" % addr_text)

    def _handle_login(self, conn, addr_text, frame):
        try:
            nickname = normalize_nickname(frame.get("nickname"))
        except ChatError as exc:
            self._send(conn, {"type": "error", "text": str(exc)})
            return None
        with self._lock:
            taken = any(info["nickname"] == nickname for info in self._clients.values())
            if taken:
                self._send(conn, {"type": "error", "text": "昵称 %s 已被占用，请换一个" % nickname})
                return None
            self._clients[conn] = {"nickname": nickname, "addr": addr_text}
            online = len(self._clients)
        self.on_event("log", message="%s 进入聊天室（%s），当前在线 %d 人" % (nickname, addr_text, online))
        self.on_event("online", count=online)
        # 进入提示只发给其他在线用户
        self._broadcast({"type": "system", "text": "%s 进入聊天室" % nickname, "online": online}, exclude=conn)
        #  newcomer 自己收到欢迎语
        self._send(conn, {"type": "welcome",
                          "text": "欢迎 %s 加入聊天室，当前在线 %d 人" % (nickname, online),
                          "online": online})
        return nickname

    def _handle_message(self, conn, nickname, frame):
        if nickname is None:
            self._send(conn, {"type": "error", "text": "请先发送 login 帧进入聊天室"})
            return
        try:
            content = validate_message(frame.get("text"))
        except ChatError as exc:
            self._send(conn, {"type": "error", "text": str(exc)})
            return
        payload = {"type": "msg", "nickname": nickname, "clock": clock(), "text": content}
        self._broadcast(payload, exclude=conn)
        self.on_event("log", message="[群聊] %s：%s" % (nickname, content[:40] + ("…" if len(content) > 40 else "")))

    def _send(self, conn, payload):
        try:
            with self._send_lock:
                conn.sendall(encode_frame(payload))
            return True
        except OSError:
            return False

    def _broadcast(self, payload, exclude=None):
        data = encode_frame(payload)
        with self._lock:
            targets = [(conn, info) for conn, info in self._clients.items() if conn is not exclude]
        dead = []
        for conn, info in targets:
            try:
                with self._send_lock:
                    conn.sendall(data)
            except OSError:
                dead.append((conn, info))
        for conn, info in dead:
            with self._lock:
                self._clients.pop(conn, None)
            try:
                conn.close()
            except OSError:
                pass
            self.on_event("log", message="%s 连接中断" % info.get("nickname"))
            if info.get("nickname"):
                self._broadcast({"type": "system",
                                 "text": "%s 离开聊天室" % info["nickname"],
                                 "online": self.online})
        self.on_event("online", count=self.online)

    def _drop_client(self, conn, nickname):
        with self._lock:
            existed = self._clients.pop(conn, None) is not None
        try:
            conn.close()
        except OSError:
            pass
        if existed:
            online = self.online
            self.on_event("log", message="%s 离开聊天室，当前在线 %d 人" % (nickname, online))
            self.on_event("online", count=online)
            if nickname:
                self._broadcast({"type": "system", "text": "%s 离开聊天室" % nickname, "online": online})


# --------------------------------------------------------------------------
# 聊天室客户端
# --------------------------------------------------------------------------
class ChatClient:
    """聊天室客户端：连接、发送消息、后台线程接收广播。

    事件 on_event(kind, **data)（在接收线程中触发）：
        connected    收到欢迎帧，字段 text、online
        system       系统提示（进入/离开），字段 text、online
        message      收到群聊消息，字段 nickname、clock、text
        error        服务器返回的错误，字段 text
        disconnected 连接断开，字段 reason
    """

    def __init__(self, nickname, on_event=None):
        self.nickname = normalize_nickname(nickname)
        self.on_event = on_event or (lambda kind, **data: None)
        self.sock = None
        self.online = 0
        self._reader_thread = None
        self._send_lock = threading.Lock()
        self._closing = False

    def connect(self, host, port, timeout=6.0):
        try:
            sock = socket.create_connection((host, port), timeout=timeout)
        except ConnectionRefusedError as exc:
            raise ChatError("连接失败：%s:%d 拒绝连接（服务器尚未启动？）" % (host, port)) from exc
        except socket.timeout as exc:
            raise ChatError("连接失败：%s:%d 超时" % (host, port)) from exc
        except OSError as exc:
            raise ChatError("连接失败：%s" % exc) from exc
        sock.settimeout(SOCKET_TIMEOUT)
        self.sock = sock
        self._closing = False
        try:
            with self._send_lock:
                sock.sendall(encode_frame({"type": "login", "nickname": self.nickname}))
        except OSError as exc:
            self.close()
            raise ChatError("发送登录帧失败：%s" % exc) from exc
        self._reader_thread = threading.Thread(target=self._read_loop, daemon=True)
        self._reader_thread.start()

    def _read_loop(self):
        reader = None
        reason = "服务器关闭了连接"
        try:
            reader = self.sock.makefile("rb")
            while not self._closing:
                frame = recv_frame(reader)
                if frame is None:
                    break
                kind = frame.get("type")
                if kind == "welcome":
                    self.online = int(frame.get("online") or 0)
                    self.on_event("connected", text=frame.get("text") or "", online=self.online)
                elif kind == "system":
                    self.online = int(frame.get("online") or self.online)
                    self.on_event("system", text=frame.get("text") or "", online=self.online)
                elif kind == "msg":
                    self.on_event("message", nickname=frame.get("nickname") or "?",
                                  clock=frame.get("clock") or clock(), text=frame.get("text") or "")
                elif kind == "error":
                    self.on_event("error", text=frame.get("text") or "未知错误")
        except ChatError as exc:
            reason = str(exc)
        except OSError as exc:
            if not self._closing:
                reason = "连接中断：%s" % exc
        finally:
            if reader is not None:
                try:
                    reader.close()
                except OSError:
                    pass
            if not self._closing:
                self.on_event("disconnected", reason=reason)

    def send_message(self, text):
        content = validate_message(text)
        sock = self.sock
        if sock is None:
            raise ChatError("尚未进入聊天室")
        try:
            with self._send_lock:
                sock.sendall(encode_frame({"type": "msg", "text": content}))
        except OSError as exc:
            raise ChatError("发送失败：连接可能已断开") from exc
        return content

    def close(self):
        self._closing = True
        sock, self.sock = self.sock, None
        if sock is not None:
            try:
                with self._send_lock:
                    sock.sendall(encode_frame({"type": "bye"}))
            except OSError:
                pass
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        thread = self._reader_thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        self._reader_thread = None
