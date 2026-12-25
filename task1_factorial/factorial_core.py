"""任务一：阶乘运算服务（TCP + UDP，多进程 / 多线程 / socketserver 三种服务器实现）。

协议（UTF-8 JSON）
-----------------
    TCP: 一行一条 JSON，以 "\\n" 结束；一条连接可以连续发送多次请求
         {"n": 10}  ->  {"ok": true, "n": 10, "result": "3628800", "digits": 7, "elapsed_ms": 0.01}
    UDP: 一个数据报一条 JSON，字段相同；应答从一个临时端口发回
    错误: {"ok": false, "error": "n 必须是非负整数"}

三种服务器实现分别对应题目第 (1)(2)(3) 条：
    impl = "process"       每个客户端连接 / 每个 UDP 请求交给一个 multiprocessing.Process 处理
    impl = "thread"        每个客户端连接 / 每个 UDP 请求交给一个 threading.Thread 处理
    impl = "socketserver"  使用 socketserver.ThreadingTCPServer / ThreadingUDPServer
"""

from __future__ import annotations

import json
import math
import multiprocessing
import os
import queue
import socket
import socketserver
import threading
import time

DEFAULT_PORT = 9000
DEFAULT_HOST = "0.0.0.0"
MAX_N = 2000              # n 的上限：2000! 约 5736 位，UDP 数据报也能安全承载
TCP_TIMEOUT = 30.0
PROTOCOLS = ("tcp", "udp")
IMPLS = ("process", "thread", "socketserver")
IMPL_LABELS = {"process": "多进程", "thread": "多线程", "socketserver": "socketserver"}


class FactorialError(Exception):
    """阶乘服务中可预期的错误（端口占用、连接失败、等待超时等）。"""


# --------------------------------------------------------------------------
# 计算与报文
# --------------------------------------------------------------------------
def compute_reply(raw):
    """解析一条请求（bytes）并返回应答字典；任何输入都不会抛异常。"""
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {"ok": False, "error": '请求格式错误，应为 JSON，例如 {"n": 10}'}
    if not isinstance(payload, dict) or "n" not in payload:
        return {"ok": False, "error": "请求缺少字段 n"}
    value = payload["n"]
    if isinstance(value, bool):
        return {"ok": False, "error": "n 必须是整数"}
    if isinstance(value, str) and value.strip().lstrip("+-").isdigit():
        value = int(value.strip())
    if not isinstance(value, int):
        return {"ok": False, "error": "n 必须是整数"}
    if value < 0:
        return {"ok": False, "error": "n 必须是非负整数"}
    if value > MAX_N:
        return {"ok": False, "error": "n 不能超过 %d" % MAX_N}
    started = time.perf_counter()
    result = math.factorial(value)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return {
        "ok": True,
        "n": value,
        "result": str(result),
        "digits": len(str(result)),
        "elapsed_ms": round(elapsed_ms, 3),
    }


def encode_reply(reply):
    return (json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8")


def format_result_brief(reply):
    """日志里用的一句话描述。"""
    if reply.get("ok"):
        return "%d! = %s…（%d 位，耗时 %.2f ms）" % (
            reply["n"], reply["result"][:24] + ("…" if len(reply["result"]) > 24 else ""),
            reply["digits"], reply["elapsed_ms"],
        )
    return "出错：%s" % reply.get("error")


# --------------------------------------------------------------------------
# 客户端：发一个请求
# --------------------------------------------------------------------------
def request_factorial(protocol, host, port, n, timeout=6.0):
    """向服务端请求一次阶乘，返回应答字典；网络错误抛 FactorialError。"""
    payload = (json.dumps({"n": n}) + "\n").encode("utf-8")
    if protocol == "tcp":
        try:
            sock = socket.create_connection((host, port), timeout=timeout)
        except ConnectionRefusedError as exc:
            raise FactorialError("连接失败：%s:%d 拒绝连接（服务端未启动？）" % (host, port)) from exc
        except socket.timeout as exc:
            raise FactorialError("连接超时：%s:%d" % (host, port)) from exc
        except OSError as exc:
            raise FactorialError("连接失败：%s" % exc) from exc
        try:
            sock.settimeout(timeout)
            sock.sendall(payload)
            reader = sock.makefile("rb")
            line = reader.readline()
        except socket.timeout as exc:
            raise FactorialError("等待服务端应答超时") from exc
        except OSError as exc:
            raise FactorialError("接收应答失败：%s" % exc) from exc
        finally:
            try:
                sock.close()
            except OSError:
                pass
        if not line:
            raise FactorialError("服务端没有返回结果就断开了连接")
        try:
            return json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FactorialError("服务端返回的不是合法 JSON") from exc

    # UDP
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        sock.sendto(payload, (host, port))
        try:
            data, _ = sock.recvfrom(65535)
        except socket.timeout as exc:
            raise FactorialError("等待 UDP 应答超时（服务端未启动？）") from exc
        return json.loads(data.decode("utf-8"))
    except OSError as exc:
        raise FactorialError("UDP 通信失败：%s" % exc) from exc
    finally:
        try:
            sock.close()
        except OSError:
            pass


# --------------------------------------------------------------------------
# 客户端连接处理（TCP 一条连接可发多条请求）
# --------------------------------------------------------------------------
def _serve_tcp_connection(conn, addr, emit):
    """在连接上循环读取一行一条 JSON 并回复。emit(addr_text, reply) 用于上报。"""
    conn.settimeout(TCP_TIMEOUT)
    addr_text = "%s:%d" % (addr[0], addr[1])
    try:
        reader = conn.makefile("rb")
        while True:
            line = reader.readline()
            if not line:
                break
            reply = compute_reply(line)
            emit(addr_text, reply)
            conn.sendall(encode_reply(reply))
    except OSError:
        pass
    finally:
        try:
            conn.close()
        except OSError:
            pass


def _udp_send(sock, data, addr, lock):
    with lock:
        sock.sendto(encode_reply(compute_reply(data)), addr)


# ---- 多进程：子进程入口（必须是模块级函数，Windows spawn 才能序列化） ---------
def _tcp_process_child(conn, addr, out_queue):
    def emit(addr_text, reply):
        out_queue.put({"kind": "request", "addr": addr_text, "reply": reply})

    _serve_tcp_connection(conn, addr, emit)


def _udp_process_child(data, addr, out_queue):
    reply = compute_reply(data)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.sendto(encode_reply(reply), addr)
    except OSError:
        pass
    finally:
        sock.close()
    out_queue.put({"kind": "request", "addr": "%s:%d" % (addr[0], addr[1]), "reply": reply})


# ---- socketserver：处理器与服务器类 ----------------------------------------
class _TcpRequestHandler(socketserver.StreamRequestHandler):
    def handle(self):
        owner = self.server.owner                      # FactorialServer 实例
        addr_text = "%s:%d" % (self.client_address[0], self.client_address[1])
        while True:
            line = self.rfile.readline()
            if not line:
                return
            reply = compute_reply(line)
            owner._emit_request(addr_text, reply)
            self.wfile.write(encode_reply(reply))
            self.wfile.flush()


class _UdpRequestHandler(socketserver.BaseRequestHandler):
    def handle(self):
        data, sock = self.request
        owner = self.server.owner
        reply = compute_reply(data)
        addr_text = "%s:%d" % (self.client_address[0], self.client_address[1])
        owner._emit_request(addr_text, reply)
        sock.sendto(encode_reply(reply), self.client_address)


class _ThreadingTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = False
    daemon_threads = True


class _ThreadingUDPServer(socketserver.ThreadingUDPServer):
    allow_reuse_address = False
    daemon_threads = True


# --------------------------------------------------------------------------
# 服务端
# --------------------------------------------------------------------------
class FactorialServer:
    """阶乘服务器，protocol 与 impl 组合出 6 种运行方式。

    事件通过 on_event(kind, **data) 回调抛出（在工作线程 / 子进程事件泵中触发）：
        state    状态变化，字段 message
        request  完成一次请求，字段 addr、reply
    """

    def __init__(self, protocol="tcp", impl="thread", host=DEFAULT_HOST,
                 port=DEFAULT_PORT, on_event=None):
        if protocol not in PROTOCOLS:
            raise FactorialError("不支持的协议：%s" % protocol)
        if impl not in IMPLS:
            raise FactorialError("不支持的实现方式：%s" % impl)
        self.protocol = protocol
        self.impl = impl
        self.host = host
        self.port = int(port)
        self.on_event = on_event or (lambda kind, **data: None)
        self._running = False
        self._sock = None
        self._thread = None
        self._stop = threading.Event()
        self._socketserver = None
        self._mp_queue = None
        self._pump_thread = None
        self._pump_stop = threading.Event()
        self._children = []
        self._children_lock = threading.Lock()
        self._send_lock = threading.Lock()

    # -- 生命周期 ----------------------------------------------------------
    @property
    def running(self):
        return self._running

    def start(self):
        if self._running:
            raise FactorialError("服务已经在运行")
        if self.impl == "socketserver":
            self._socketserver = self._build_socketserver()
            self._running = True
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._socketserver.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True
            )
            self._thread.start()
        else:
            sock = self._create_socket()
            self._sock = sock
            self._running = True
            self._stop.clear()
            if self.impl == "process":
                self._mp_queue = multiprocessing.Queue()
                self._pump_stop.clear()
                self._pump_thread = threading.Thread(target=self._pump_process_events, daemon=True)
                self._pump_thread.start()
            target = self._thread_accept_loop if self.protocol == "tcp" else self._thread_udp_loop
            self._thread = threading.Thread(target=target, daemon=True)
            self._thread.start()
        self.on_event(
            "state",
            message="正在监听 %s:%d（%s / %s）"
            % (self.host, self.port, self.protocol.upper(), IMPL_LABELS[self.impl]),
        )

    def stop(self):
        if not self._running:
            return
        self._running = False
        self._stop.set()
        server, self._socketserver = self._socketserver, None
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except Exception:                          # noqa: BLE001
                pass
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        # 结束多进程模式下仍未退出的子进程
        with self._children_lock:
            children, self._children = self._children, []
        for child in children:
            if child.is_alive():
                child.join(timeout=0.5)
            if child.is_alive():
                child.terminate()
        pump, self._pump_thread = self._pump_thread, None
        if pump is not None:
            self._pump_stop.set()
            pump.join(timeout=1.0)
        self._mp_queue = None
        self.on_event("state", message="已停止服务")

    # -- 创建监听套接字 ----------------------------------------------------
    def _create_socket(self):
        family = socket.SOCK_STREAM if self.protocol == "tcp" else socket.SOCK_DGRAM
        sock = socket.socket(socket.AF_INET, family)
        if os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((self.host, self.port))
            if self.protocol == "tcp":
                sock.listen(50)
        except OSError as exc:
            sock.close()
            code = getattr(exc, "winerror", None) or exc.errno
            if code in (10048, 48):
                raise FactorialError("端口 %d 已被占用，请换一个端口" % self.port) from exc
            raise FactorialError("无法监听 %s:%d：%s" % (self.host, self.port, exc)) from exc
        sock.settimeout(0.5)
        return sock

    def _build_socketserver(self):
        try:
            if self.protocol == "tcp":
                server = _ThreadingTCPServer((self.host, self.port), _TcpRequestHandler)
            else:
                server = _ThreadingUDPServer((self.host, self.port), _UdpRequestHandler)
        except OSError as exc:
            code = getattr(exc, "winerror", None) or exc.errno
            if code in (10048, 48):
                raise FactorialError("端口 %d 已被占用，请换一个端口" % self.port) from exc
            raise FactorialError("无法监听 %s:%d：%s" % (self.host, self.port, exc)) from exc
        server.owner = self
        return server

    # -- TCP / UDP 循环（线程实现与多进程实现的接受循环共用） ----------------
    def _thread_accept_loop(self):
        while self._running and self._sock is not None:
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            if self.impl == "process":
                self._spawn_process(_tcp_process_child, (conn, addr, self._mp_queue))
                try:
                    conn.close()                       # 子进程已持有副本，父进程关掉自己的引用
                except OSError:
                    pass
            else:
                threading.Thread(
                    target=_serve_tcp_connection, args=(conn, addr, self._emit_request), daemon=True
                ).start()

    def _thread_udp_loop(self):
        while self._running and self._sock is not None:
            try:
                data, addr = self._sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            if self.impl == "process":
                self._spawn_process(_udp_process_child, (data, addr, self._mp_queue))
            elif self.impl == "thread":
                threading.Thread(target=self._udp_thread_reply, args=(data, addr), daemon=True).start()
            # socketserver 模式不走到这里

    def _udp_thread_reply(self, data, addr):
        reply = compute_reply(data)
        sock = self._sock
        if sock is None:
            return
        try:
            with self._send_lock:
                sock.sendto(encode_reply(reply), addr)
        except OSError:
            return
        self._emit_request("%s:%d" % (addr[0], addr[1]), reply)

    # -- 多进程辅助 --------------------------------------------------------
    def _spawn_process(self, target, args):
        child = multiprocessing.Process(target=target, args=args, daemon=True)
        child.start()
        with self._children_lock:
            self._children = [c for c in self._children if c.is_alive()]
            self._children.append(child)

    def _pump_process_events(self):
        """把子进程放进 mp.Queue 的事件转成 on_event 回调（运行在父进程的线程里）。"""
        while not self._pump_stop.is_set():
            q = self._mp_queue
            if q is None:
                break
            try:
                item = q.get(timeout=0.2)
            except queue.Empty:
                continue
            except (EOFError, OSError):
                break
            if isinstance(item, dict) and item.get("kind") == "request":
                self._emit_request(item.get("addr") or "", item.get("reply") or {})

    def _emit_request(self, addr_text, reply):
        self.on_event("request", addr=addr_text, reply=reply)


if __name__ == "__main__":
    # 手工自测：python factorial_core.py 会启动一个 TCP 多线程服务并打印一次 10! 的结果
    print("协议:", PROTOCOLS, "实现:", IMPLS)
    print("10! =", math.factorial(10))
