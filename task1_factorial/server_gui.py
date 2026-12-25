"""阶乘运算服务器 —— 图形界面。

运行：python server_gui.py
      python server_gui.py --protocol tcp --impl thread --port 9000

协议可选 TCP / UDP；服务器实现可选 多进程 / 多线程 / socketserver，共 6 种组合。
"""

from __future__ import annotations

import argparse
import os
import queue
import sys
import time
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

import factorial_core
from factorial_core import FactorialError, FactorialServer, IMPL_LABELS, format_result_brief

APP_TITLE = "阶乘运算服务器"
UI_FONT = ("Microsoft YaHei UI", 10)
LOG_FONT = ("Microsoft YaHei UI", 9)


class ServerApp:
    def __init__(self, root, args):
        self.root = root
        self.args = args
        self.events = queue.Queue()
        self.server = None
        self.count = 0
        self._build_ui()
        self._apply_args()
        self.root.after(80, self._drain_events)

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        self.root.title(APP_TITLE)
        self.root.geometry(self.args.geometry or "780x560")
        self.root.minsize(700, 500)
        style = ttk.Style()
        style.configure("TButton", font=UI_FONT, padding=(10, 4))
        style.configure("TLabel", font=UI_FONT)
        style.configure("TRadiobutton", font=UI_FONT)
        style.configure("TLabelframe.Label", font=UI_FONT)

        main = ttk.Frame(self.root, padding=12)
        main.pack(fill=tk.BOTH, expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(2, weight=1)

        setup = ttk.LabelFrame(main, text=" 服务设置 ", padding=12)
        setup.grid(row=0, column=0, sticky="ew")

        ttk.Label(setup, text="协议：").grid(row=0, column=0, sticky="w")
        self.protocol_var = tk.StringVar(value="tcp")
        ttk.Radiobutton(setup, text="TCP", value="tcp", variable=self.protocol_var,
                        command=self._on_choice).grid(row=0, column=1, padx=(0, 14))
        ttk.Radiobutton(setup, text="UDP", value="udp", variable=self.protocol_var,
                        command=self._on_choice).grid(row=0, column=2, padx=(0, 24))

        ttk.Label(setup, text="服务器实现：").grid(row=0, column=3, sticky="w")
        self.impl_var = tk.StringVar(value="thread")
        for index, impl in enumerate(factorial_core.IMPLS):
            ttk.Radiobutton(setup, text=IMPL_LABELS[impl], value=impl, variable=self.impl_var,
                            command=self._on_choice).grid(row=0, column=4 + index, padx=(0, 8))

        ttk.Label(setup, text="监听端口：").grid(row=1, column=0, sticky="w", pady=(12, 0))
        self.port_var = tk.StringVar(value=str(factorial_core.DEFAULT_PORT))
        self.port_entry = ttk.Entry(setup, textvariable=self.port_var, width=8, font=UI_FONT)
        self.port_entry.grid(row=1, column=1, sticky="w", pady=(12, 0))
        self.start_btn = ttk.Button(setup, text="开始服务", command=self.on_start)
        self.start_btn.grid(row=1, column=2, columnspan=2, padx=(14, 0), pady=(12, 0), sticky="w")
        self.stop_btn = ttk.Button(setup, text="停止服务", command=self.on_stop, state=tk.DISABLED)
        self.stop_btn.grid(row=1, column=4, pady=(12, 0), sticky="w")

        ttk.Label(setup, text="状态：").grid(row=2, column=0, sticky="w", pady=(12, 0))
        self.status_var = tk.StringVar(value="未启动")
        ttk.Label(setup, textvariable=self.status_var).grid(
            row=2, column=1, columnspan=6, sticky="w", pady=(12, 0)
        )

        stats = ttk.LabelFrame(main, text=" 运行统计 ", padding=12)
        stats.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        stats.columnconfigure(1, weight=1)
        ttk.Label(stats, text="已处理请求：").grid(row=0, column=0, sticky="w")
        self.count_var = tk.StringVar(value="0")
        ttk.Label(stats, textvariable=self.count_var, foreground="#1a7f37").grid(row=0, column=1, sticky="w")
        ttk.Label(stats, text="最近结果：").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.last_var = tk.StringVar(value="—")
        ttk.Label(stats, textvariable=self.last_var).grid(row=1, column=1, sticky="w", pady=(6, 0))

        log_box = ttk.LabelFrame(main, text=" 运行日志 ", padding=8)
        log_box.grid(row=2, column=0, sticky="nsew", pady=(10, 0))
        log_box.rowconfigure(0, weight=1)
        log_box.columnconfigure(0, weight=1)
        self.log_text = ScrolledText(log_box, height=12, wrap="word", state=tk.DISABLED,
                                     font=LOG_FONT, relief="flat", borderwidth=0)
        self.log_text.grid(row=0, column=0, sticky="nsew")

        bar = ttk.Frame(main)
        bar.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        ttk.Button(bar, text="清空日志", command=self.on_clear_log).pack(side=tk.LEFT)

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ------------------------------------------------------------- 工具方法
    def _log(self, message):
        stamp = time.strftime("%H:%M:%S")
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, "[%s] %s\n" % (stamp, message))
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _on_choice(self):
        if self.server is not None and self.server.running:
            self.status_var.set("运行中不能切换协议/实现方式，请先停止服务")

    # -------------------------------------------------------------- 事件泵
    def _on_server_event(self, kind, **data):
        self.events.put((kind, data))

    def _drain_events(self):
        try:
            while True:
                kind, data = self.events.get_nowait()
                self._dispatch(kind, data)
        except queue.Empty:
            pass
        if self.root.winfo_exists():
            self.root.after(80, self._drain_events)

    def _dispatch(self, kind, data):
        if kind == "state":
            message = data.get("message") or ""
            self.status_var.set(message)
            if message:
                self._log(message)
        elif kind == "request":
            self.count += 1
            self.count_var.set(str(self.count))
            reply = data.get("reply") or {}
            addr = data.get("addr") or "?"
            self.last_var.set(format_result_brief(reply))
            self._log("%s -> n=%s  %s" % (addr, reply.get("n"), format_result_brief(reply)))

    # --------------------------------------------------------------- 动作
    def on_start(self):
        if self.server is not None and self.server.running:
            return
        port_text = self.port_var.get().strip()
        if not port_text.isdigit() or not (0 < int(port_text) < 65536):
            self.status_var.set("端口非法：请输入 1-65535 之间的整数")
            return
        server = FactorialServer(
            protocol=self.protocol_var.get(),
            impl=self.impl_var.get(),
            host="0.0.0.0",
            port=int(port_text),
            on_event=self._on_server_event,
        )
        try:
            server.start()
        except FactorialError as exc:
            self.status_var.set(str(exc))
            self._log("[错误] %s" % exc)
            return
        self.server = server
        self.start_btn.configure(state=tk.DISABLED)
        self.stop_btn.configure(state=tk.NORMAL)
        self.port_entry.configure(state=tk.DISABLED)
        self.count = 0
        self.count_var.set("0")
        self.last_var.set("—")

    def on_stop(self):
        if self.server is None:
            return
        self.server.stop()
        self.server = None
        self.start_btn.configure(state=tk.NORMAL)
        self.stop_btn.configure(state=tk.DISABLED)
        self.port_entry.configure(state=tk.NORMAL)

    def on_clear_log(self):
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def on_close(self):
        if self.server is not None:
            try:
                self.server.stop()
            except Exception:                       # noqa: BLE001
                pass
        self.root.destroy()

    # ------------------------------------------------------- 命令行（演示用）
    def _apply_args(self):
        if self.args.protocol:
            self.protocol_var.set(self.args.protocol)
        if self.args.impl:
            self.impl_var.set(self.args.impl)
        if self.args.port:
            self.port_var.set(str(self.args.port))
        if self.args.auto_start:
            self.root.after(500, self.on_start)


def enable_dpi_awareness():
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="阶乘运算服务器")
    parser.add_argument("--protocol", choices=("tcp", "udp"), default=None)
    parser.add_argument("--impl", choices=("process", "thread", "socketserver"), default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--geometry", default=None)
    parser.add_argument("--auto-start", action="store_true", help="启动后自动开始服务（演示用）")
    parser.add_argument("--dpi-aware", action="store_true")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.dpi_aware:
        enable_dpi_awareness()
    root = tk.Tk()
    ServerApp(root, args)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
