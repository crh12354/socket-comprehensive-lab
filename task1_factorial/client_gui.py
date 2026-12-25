"""阶乘运算客户端 —— 图形界面。

运行：python client_gui.py
      python client_gui.py --protocol udp --host 127.0.0.1 --port 9000
"""

from __future__ import annotations

import argparse
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

import factorial_core
from factorial_core import FactorialError

APP_TITLE = "阶乘运算客户端"
UI_FONT = ("Microsoft YaHei UI", 10)
LOG_FONT = ("Microsoft YaHei UI", 9)
COLOR_OK = "#1a7f37"
COLOR_BAD = "#c62828"
COLOR_NORMAL = "#333333"


class ClientApp:
    def __init__(self, root, args):
        self.root = root
        self.args = args
        self.events = queue.Queue()
        self.busy = False
        self._build_ui()
        self._apply_args()
        self.root.after(80, self._drain_events)

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        self.root.title(APP_TITLE)
        self.root.geometry(self.args.geometry or "780x600")
        self.root.minsize(700, 540)
        style = ttk.Style()
        style.configure("TButton", font=UI_FONT, padding=(10, 4))
        style.configure("TLabel", font=UI_FONT)
        style.configure("TRadiobutton", font=UI_FONT)
        style.configure("TLabelframe.Label", font=UI_FONT)

        main = ttk.Frame(self.root, padding=12)
        main.pack(fill=tk.BOTH, expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(3, weight=1)

        # 1) 服务端
        server_box = ttk.LabelFrame(main, text=" 服务端 ", padding=12)
        server_box.grid(row=0, column=0, sticky="ew")
        ttk.Label(server_box, text="协议：").grid(row=0, column=0, sticky="w")
        self.protocol_var = tk.StringVar(value="tcp")
        ttk.Radiobutton(server_box, text="TCP", value="tcp", variable=self.protocol_var).grid(
            row=0, column=1, padx=(0, 14)
        )
        ttk.Radiobutton(server_box, text="UDP", value="udp", variable=self.protocol_var).grid(
            row=0, column=2, padx=(0, 24)
        )
        ttk.Label(server_box, text="服务器 IP：").grid(row=0, column=3, sticky="w")
        self.host_var = tk.StringVar(value="127.0.0.1")
        ttk.Entry(server_box, textvariable=self.host_var, width=15, font=UI_FONT).grid(row=0, column=4)
        ttk.Label(server_box, text="端口：").grid(row=0, column=5, sticky="w", padx=(12, 0))
        self.port_var = tk.StringVar(value=str(factorial_core.DEFAULT_PORT))
        ttk.Entry(server_box, textvariable=self.port_var, width=7, font=UI_FONT).grid(row=0, column=6)

        # 2) 计算
        calc_box = ttk.LabelFrame(main, text=" 阶乘计算 ", padding=12)
        calc_box.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        calc_box.columnconfigure(3, weight=1)
        ttk.Label(calc_box, text="整数 n：").grid(row=0, column=0, sticky="w")
        self.n_var = tk.StringVar(value="10")
        self.n_entry = ttk.Entry(calc_box, textvariable=self.n_var, width=10, font=UI_FONT)
        self.n_entry.grid(row=0, column=1, sticky="w")
        self.calc_btn = ttk.Button(calc_box, text="计算阶乘", command=self.on_send)
        self.calc_btn.grid(row=0, column=2, padx=(12, 0))
        ttk.Label(calc_box, text="（0 ≤ n ≤ %d）" % factorial_core.MAX_N,
                  foreground="#666666").grid(row=0, column=3, sticky="w", padx=(10, 0))

        # 3) 结果
        result_box = ttk.LabelFrame(main, text=" 计算结果 ", padding=12)
        result_box.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        result_box.columnconfigure(0, weight=1)
        self.result_var = tk.StringVar(value="—")
        self.result_label = ttk.Label(result_box, textvariable=self.result_var,
                                      font=("Microsoft YaHei UI", 13, "bold"), foreground=COLOR_NORMAL,
                                      wraplength=680, justify="left")
        self.result_label.grid(row=0, column=0, sticky="w")
        self.meta_var = tk.StringVar(value="")
        ttk.Label(result_box, textvariable=self.meta_var, foreground="#666666").grid(
            row=1, column=0, sticky="w", pady=(6, 0)
        )

        # 4) 日志
        log_box = ttk.LabelFrame(main, text=" 通信日志 ", padding=8)
        log_box.grid(row=3, column=0, sticky="nsew", pady=(10, 0))
        log_box.rowconfigure(0, weight=1)
        log_box.columnconfigure(0, weight=1)
        self.log_text = ScrolledText(log_box, height=10, wrap="word", state=tk.DISABLED,
                                     font=LOG_FONT, relief="flat", borderwidth=0)
        self.log_text.grid(row=0, column=0, sticky="nsew")

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ------------------------------------------------------------- 工具方法
    def _log(self, message):
        stamp = time.strftime("%H:%M:%S")
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, "[%s] %s\n" % (stamp, message))
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _set_result(self, text, color=COLOR_NORMAL):
        self.result_var.set(text)
        self.result_label.configure(foreground=color)

    # -------------------------------------------------------------- 事件泵
    def _drain_events(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                self._dispatch(kind, payload)
        except queue.Empty:
            pass
        if self.root.winfo_exists():
            self.root.after(80, self._drain_events)

    def _dispatch(self, kind, payload):
        if kind == "_idle":
            self.busy = False
            self.calc_btn.configure(state=tk.NORMAL)
        elif kind == "ok":
            reply = payload
            self.result_var.set("%d! = %s" % (reply["n"], reply["result"]))
            self.result_label.configure(foreground=COLOR_OK)
            self.meta_var.set("共 %d 位，服务端计算耗时 %.3f ms" % (reply["digits"], reply["elapsed_ms"]))
            self._log("收到应答：%d! 共 %d 位" % (reply["n"], reply["digits"]))
        elif kind == "remote_error":
            self._set_result("服务端返回错误：%s" % payload, COLOR_BAD)
            self.meta_var.set("")
            self._log("[错误] 服务端返回：%s" % payload)
        elif kind == "net_error":
            self._set_result("请求失败：%s" % payload, COLOR_BAD)
            self.meta_var.set("")
            self._log("[错误] %s" % payload)
        elif kind == "log":
            self._log(payload)

    # --------------------------------------------------------------- 动作
    def on_send(self):
        if self.busy:
            return
        text = self.n_var.get().strip()
        try:
            n = int(text)
        except ValueError:
            self._set_result("请输入一个整数", COLOR_BAD)
            self._log("[错误] 输入不是整数：%r" % text)
            return
        port_text = self.port_var.get().strip()
        if not port_text.isdigit() or not (0 < int(port_text) < 65536):
            self._set_result("端口非法：请输入 1-65535 之间的整数", COLOR_BAD)
            return
        protocol = self.protocol_var.get()
        host = self.host_var.get().strip() or "127.0.0.1"
        port = int(port_text)
        self.busy = True
        self.calc_btn.configure(state=tk.DISABLED)
        self._log("发送请求：%s %s:%d  n=%d" % (protocol.upper(), host, port, n))
        threading.Thread(target=self._worker, args=(protocol, host, port, n), daemon=True).start()

    def _worker(self, protocol, host, port, n):
        try:
            reply = factorial_core.request_factorial(protocol, host, port, n)
        except FactorialError as exc:
            self.events.put(("net_error", str(exc)))
        except Exception as exc:                    # noqa: BLE001 - 界面兜底，避免线程静默崩溃
            self.events.put(("net_error", "未知错误：%s" % exc))
        else:
            if reply.get("ok"):
                self.events.put(("ok", reply))
            else:
                self.events.put(("remote_error", reply.get("error") or "未知错误"))
        finally:
            self.events.put(("_idle", None))

    def on_close(self):
        self.root.destroy()

    # ------------------------------------------------------- 命令行（演示用）
    def _apply_args(self):
        if self.args.protocol:
            self.protocol_var.set(self.args.protocol)
        if self.args.host:
            self.host_var.set(self.args.host)
        if self.args.port:
            self.port_var.set(str(self.args.port))
        if self.args.auto_n:
            values = list(self.args.auto_n)
            for index, value in enumerate(values):
                self.root.after(500 + index * 900, lambda v=value: self._demo_send(v))

    def _demo_send(self, value):
        self.n_var.set(str(value))
        self.on_send()


def enable_dpi_awareness():
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="阶乘运算客户端")
    parser.add_argument("--protocol", choices=("tcp", "udp"), default=None)
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--auto-n", action="append", type=int, default=None,
                        help="自动依次计算这些整数（演示用，可重复）")
    parser.add_argument("--geometry", default=None)
    parser.add_argument("--dpi-aware", action="store_true")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.dpi_aware:
        enable_dpi_awareness()
    root = tk.Tk()
    ClientApp(root, args)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
