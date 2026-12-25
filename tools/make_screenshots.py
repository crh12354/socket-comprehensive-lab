"""生成系统文档所需的界面截图。

思路：真实启动各 GUI 进程，用命令行参数让程序自动完成操作（阶乘请求、端口扫描、
进入聊天室并发言等），再用 win_capture（PrintWindow）按窗口标题抓图。

运行（仓库根目录）：
    python tools/make_screenshots.py
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time

import win_capture

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "docs", "images")
DEMO_DIR = os.path.join(ROOT, "tools", "demo_data")
LOG_PATH = os.path.join(DEMO_DIR, "demo.log")
PYTHON = sys.executable


def free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def wait_window(title, timeout=30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        hwnd = win_capture.find_window(title)
        if hwnd:
            return hwnd
        time.sleep(0.2)
    raise SystemExit("等待窗口超时：%s" % title)


def capture(title, filename):
    hwnd = wait_window(title)
    path = os.path.join(OUT_DIR, filename)
    width, height = win_capture.capture_window(hwnd, path)
    print("  截图已保存：%s  %dx%d" % (filename, width, height))


def wait_log(marker, timeout=120.0, start_offset=0):
    """等待 demo.log 中出现某个标记（用于等待端口扫描结束）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with open(LOG_PATH, "r", encoding="utf-8", errors="replace") as handle:
                handle.seek(start_offset)
                if marker in handle.read():
                    return True
        except OSError:
            pass
        time.sleep(0.5)
    print("  等待日志标记超时：%s" % marker)
    return False


def log_size():
    try:
        return os.path.getsize(LOG_PATH)
    except OSError:
        return 0


def spawn(script, args, geometry):
    cmd = [PYTHON, os.path.join(ROOT, script)] + list(args)
    cmd += ["--geometry", geometry, "--dpi-aware"]
    os.makedirs(DEMO_DIR, exist_ok=True)
    log = open(LOG_PATH, "a", encoding="utf-8")
    log.write("\n===== %s %s =====\n" % (script, " ".join(args)))
    log.flush()
    return subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=log)


def stop(proc):
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


# --------------------------------------------------------------------------
# 任务一：阶乘服务（截图 1、2 为 TCP 多线程，3、4 为 UDP socketserver）
# --------------------------------------------------------------------------
def demo_factorial(protocol, impl, port, values, server_shot, client_shot, geometry, title_prefix):
    print("[阶乘] %s / %s" % (protocol.upper(), impl))
    server = spawn("task1_factorial/server_gui.py",
                   ["--protocol", protocol, "--impl", impl, "--port", str(port), "--auto-start"],
                   geometry)
    client = None
    try:
        time.sleep(2.5)
        args = ["--protocol", protocol, "--host", "127.0.0.1", "--port", str(port)]
        for value in values:
            args += ["--auto-n", str(value)]
        client = spawn("task1_factorial/client_gui.py", args, geometry)
        time.sleep(1.6 + 0.9 * len(values))
        capture("阶乘运算服务器", server_shot)
        capture("阶乘运算客户端", client_shot)
    finally:
        stop(client)
        stop(server)


# --------------------------------------------------------------------------
# 任务二：端口扫描
# --------------------------------------------------------------------------
def demo_portscan(geometry):
    print("[端口扫描] 全端口 1-65535，线程池")
    offset = log_size()
    scanner = spawn(
        "task2_portscan/portscan_gui.py",
        ["--host", "127.0.0.1", "--start", "1", "--end", "65535",
         "--mode", "threadpool", "--workers", "300", "--timeout", "0.15", "--auto-scan"],
        geometry,
    )
    try:
        wait_log("[demo] ", timeout=180, start_offset=offset)
        time.sleep(1.0)
        capture("端口扫描器", "05-portscan.png")
    finally:
        stop(scanner)


# --------------------------------------------------------------------------
# 任务三：聊天室
# --------------------------------------------------------------------------
def demo_chat(geometry):
    print("[聊天室] 两个用户进入、发言、离开")
    port = free_port()
    server = spawn("task3_chatroom/server_gui.py", ["--port", str(port), "--auto-start"], geometry)
    xiaohong = None
    xiaoming = None
    try:
        time.sleep(2.2)
        xiaohong = spawn(
            "task3_chatroom/client_gui.py",
            ["--nickname", "小红", "--host", "127.0.0.1", "--port", str(port), "--auto-connect",
             "--script", "2.0|大家好，我是小红",
             "--script", "4.0|今晚八点一起复习计算机网络吗？"],
            geometry,
        )
        time.sleep(1.2)
        xiaoming = spawn(
            "task3_chatroom/client_gui.py",
            ["--nickname", "小明", "--host", "127.0.0.1", "--port", str(port), "--auto-connect",
             "--script", "1.8|我是小明，收到啦，八点见！"],
            geometry,
        )
        time.sleep(6.2)
        capture("聊天室客户端 · 小红", "07-chat-xiaohong.png")
        # 结束小红进程 = 小红离开，服务器会向其他人广播"小红 离开聊天室"
        stop(xiaohong)
        xiaohong = None
        time.sleep(2.2)
        capture("聊天室客户端 · 小明", "08-chat-xiaoming.png")
        capture("聊天室服务器", "06-chat-server.png")
    finally:
        stop(xiaohong)
        stop(xiaoming)
        stop(server)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    os.makedirs(DEMO_DIR, exist_ok=True)
    only = sys.argv[1] if len(sys.argv) > 1 else "all"
    if only == "all":
        with open(LOG_PATH, "w", encoding="utf-8") as handle:
            handle.write("demo log\n")
    width, height = win_capture.user32.GetSystemMetrics(0), win_capture.user32.GetSystemMetrics(1)
    win_w = min(860, max(760, width - 220))
    win_h = min(660, max(560, height - 220))
    geometry = "%dx%d+60+40" % (win_w, win_h)
    print("屏幕 %dx%d，窗口 %s" % (width, height, geometry))

    if only in ("all", "factorial"):
        demo_factorial("tcp", "thread", free_port(), [10, 20],
                       "01-factorial-server-tcp.png", "02-factorial-client-tcp.png", geometry, "TCP")
        demo_factorial("udp", "socketserver", free_port(), [15],
                       "03-factorial-server-udp.png", "04-factorial-client-udp.png", geometry, "UDP")
    if only in ("all", "portscan"):
        demo_portscan(geometry)
    if only in ("all", "chat"):
        demo_chat(geometry)
    print("截图已保存到：%s" % OUT_DIR)
    return 0


if __name__ == "__main__":
    sys.exit(main())
