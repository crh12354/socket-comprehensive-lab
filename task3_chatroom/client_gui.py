"""聊天室客户端 —— 图形界面。

运行：python client_gui.py
      python client_gui.py --nickname 小明 --host 127.0.0.1 --port 9200 --auto-connect
"""

from __future__ import annotations

import argparse
import queue
import sys
import threading
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

import chat_core
from chat_core import ChatClient, ChatError

APP_TITLE = "聊天室客户端"
UI_FONT = ("Microsoft YaHei UI", 10)
COLOR_OK = "#1a7f37"
COLOR_BAD = "#c62828"
COLOR_MUTED = "#666666"
COLOR_SELF = "#1a4f8a"


class ClientApp:
    def __init__(self, root, args):
        self.root = root
        self.args = args
        self.events = queue.Queue()
        self.client = None
        self.joined = False
        self._build_ui()
        self._apply_args()
        self.root.after(80, self._drain_events)

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        self.root.title(APP_TITLE)
        self.root.geometry(self.args.geometry or "820x640")
        self.root.minsize(740, 560)
        style = ttk.Style()
        style.configure("TButton", font=UI_FONT, padding=(10, 4))
        style.configure("TLabel", font=UI_FONT)
        style.configure("TLabelframe.Label", font=UI_FONT)

        main = ttk.Frame(self.root, padding=12)
        main.pack(fill=tk.BOTH, expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(2, weight=1)

        # 1) 连接设置
        top = ttk.LabelFrame(main, text=" 聊天室设置 ", padding=12)
        top.grid(row=0, column=0, sticky="ew")
        ttk.Label(top, text="昵称：").grid(row=0, column=0, sticky="w")
        self.nick_var = tk.StringVar(value="用户")
        self.nick_entry = ttk.Entry(top, textvariable=self.nick_var, width=12, font=UI_FONT)
        self.nick_entry.grid(row=0, column=1, sticky="w")
        ttk.Label(top, text="服务器 IP：").grid(row=0, column=2, sticky="w", padx=(16, 0))
        self.host_var = tk.StringVar(value="127.0.0.1")
        ttk.Entry(top, textvariable=self.host_var, width=15, font=UI_FONT).grid(row=0, column=3, sticky="w")
        ttk.Label(top, text="端口：").grid(row=0, column=4, sticky="w", padx=(12, 0))
        self.port_var = tk.StringVar(value=str(chat_core.DEFAULT_PORT))
        ttk.Entry(top, textvariable=self.port_var, width=7, font=UI_FONT).grid(row=0, column=5, sticky="w")
        self.join_btn = ttk.Button(top, text="加入聊天室", command=self.on_join)
        self.join_btn.grid(row=1, column=0, sticky="w", pady=(10, 0))
        self.leave_btn = ttk.Button(top, text="离开", command=self.on_leave, state=tk.DISABLED)
        self.leave_btn.grid(row=1, column=1, sticky="w", padx=(8, 0), pady=(10, 0))

        # 2) 消息区
        msg_box = ttk.LabelFrame(main, text=" 群聊消息 ", padding=8)
        msg_box.grid(row=2, column=0, sticky="nsew", pady=(10, 0))
        msg_box.rowconfigure(0, weight=1)
        msg_box.columnconfigure(0, weight=1)
        self.msg_text = ScrolledText(msg_box, height=16, wrap="word", state=tk.DISABLED,
                                     font=("Microsoft YaHei UI", 10), relief="flat", borderwidth=0)
        self.msg_text.grid(row=0, column=0, sticky="nsew")
        self.msg_text.tag_configure("system", foreground="#8a6d3b")
        self.msg_text.tag_configure("error", foreground=COLOR_BAD)
        self.msg_text.tag_configure("self", foreground=COLOR_SELF)
        self.msg_text.tag_configure("peer", foreground="#222222")

        # 3) 输入区
        bottom = ttk.Frame(main)
        bottom.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        bottom.columnconfigure(0, weight=1)
        self.input_var = tk.StringVar()
        self.input_entry = ttk.Entry(bottom, textvariable=self.input_var,
                                     font=("Microsoft YaHei UI", 11), state=tk.DISABLED)
        self.input_entry.grid(row=0, column=0, sticky="ew")
        self.input_entry.bind("<Return>", lambda _e: self.on_send())
        self.input_entry.bind("<KeyRelease>", self._update_counter)
        self.send_btn = ttk.Button(bottom, text="发送", width=8, command=self.on_send,
                                   state=tk.DISABLED)
        self.send_btn.grid(row=0, column=1, padx=(8, 0))
        self.counter_var = tk.StringVar(value="0 / %d 字" % chat_core.MAX_MESSAGE)
        self.counter_label = ttk.Label(bottom, textvariable=self.counter_var, width=12,
                                       anchor="e", foreground=COLOR_MUTED)
        self.counter_label.grid(row=0, column=2, padx=(8, 0))

        # 4) 状态栏
        status = ttk.Frame(main)
        status.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        self.status_var = tk.StringVar(value="状态：未加入聊天室")
        ttk.Label(status, textvariable=self.status_var).pack(side=tk.LEFT)
        self.online_var = tk.StringVar(value="在线 0 人")
        ttk.Label(status, textvariable=self.online_var, foreground=COLOR_MUTED).pack(side=tk.RIGHT)

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._update_counter()

    # ------------------------------------------------------------- 工具方法
    def _append(self, text, tag):
        self.msg_text.configure(state=tk.NORMAL)
        self.msg_text.insert(tk.END, text + "\n", tag)
        self.msg_text.see(tk.END)
        self.msg_text.configure(state=tk.DISABLED)

    def _update_counter(self, _event=None):
        count = len(self.input_var.get())
        self.counter_var.set("%d / %d 字" % (count, chat_core.MAX_MESSAGE))
        self.counter_label.configure(foreground=COLOR_BAD if count > chat_core.MAX_MESSAGE else COLOR_MUTED)

    def _set_joined(self, joined):
        self.joined = joined
        state = tk.NORMAL if joined else tk.DISABLED
        self.input_entry.configure(state=state)
        self.send_btn.configure(state=state)
        self.join_btn.configure(state=tk.DISABLED if joined else tk.NORMAL)
        self.leave_btn.configure(state=tk.NORMAL if joined else tk.DISABLED)
        if joined:
            self.input_entry.focus_set()

    def _set_online(self, online):
        try:
            online = int(online or 0)
        except (TypeError, ValueError):
            online = 0
        self.online_var.set("在线 %d 人" % online)

    # -------------------------------------------------------------- 事件泵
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
        if kind == "connected":
            self._set_joined(True)
            self.status_var.set("状态：已加入聊天室")
            self._set_online(data.get("online"))
            self._append("*** %s ***" % (data.get("text") or "欢迎加入聊天室"), "system")
            self._run_script()
        elif kind == "system":
            self._append("*** %s ***" % (data.get("text") or ""), "system")
            if data.get("online") is not None:
                self._set_online(data.get("online"))
        elif kind == "message":
            self._append("[%s] %s：%s" % (data.get("clock"), data.get("nickname"), data.get("text")), "peer")
        elif kind == "error":
            self._append("*** %s ***" % (data.get("text") or "服务器返回错误"), "error")
            self.status_var.set("状态：%s" % (data.get("text") or "出错"))
            if not self.joined and self.client is not None:
                client, self.client = self.client, None
                threading.Thread(target=client.close, daemon=True).start()
                self._set_joined(False)
        elif kind == "disconnected":
            self._set_joined(False)
            self.status_var.set("状态：已离开聊天室（%s）" % (data.get("reason") or "连接关闭"))
            self._append("*** %s ***" % (data.get("reason") or "连接已关闭"), "system")
        elif kind == "net_error":
            self._set_joined(False)
            self.status_var.set("状态：%s" % data)
            self._append("*** %s ***" % data, "error")

    # --------------------------------------------------------------- 动作
    def on_join(self):
        if self.client is not None:
            return
        try:
            nickname = chat_core.normalize_nickname(self.nick_var.get())
        except ChatError as exc:
            self.status_var.set("状态：%s" % exc)
            self._append("*** %s ***" % exc, "error")
            return
        port_text = self.port_var.get().strip()
        if not port_text.isdigit() or not (0 < int(port_text) < 65536):
            self.status_var.set("状态：端口非法（1-65535）")
            return
        host = self.host_var.get().strip() or "127.0.0.1"
        port = int(port_text)
        self.status_var.set("状态：正在连接 %s:%d …" % (host, port))
        self.root.title("%s · %s" % (APP_TITLE, nickname))
        client = ChatClient(nickname, on_event=self._on_client_event)
        self.client = client
        threading.Thread(target=self._connect_worker, args=(client, host, port), daemon=True).start()

    def _connect_worker(self, client, host, port):
        try:
            client.connect(host, port)
        except ChatError as exc:
            if self.client is client:
                self.client = None
                self.events.put(("net_error", str(exc)))

    def _on_client_event(self, kind, **data):
        self.events.put((kind, data))

    def on_send(self):
        text = self.input_var.get()
        try:
            content = chat_core.validate_message(text)
        except ChatError as exc:
            self._append("*** %s ***" % exc, "error")
            self.status_var.set("状态：%s" % exc)
            return
        client = self.client
        if client is None or not self.joined:
            self._append("*** 尚未加入聊天室，消息未发送 ***", "error")
            return
        try:
            content = client.send_message(content)
        except ChatError as exc:
            self._append("*** %s ***" % exc, "error")
            self.status_var.set("状态：%s" % exc)
            return
        self._append("[%s] %s：%s" % (chat_core.clock(), client.nickname, content), "self")
        self.input_var.set("")
        self._update_counter()

    def on_leave(self):
        client, self.client = self.client, None
        self._set_joined(False)
        self.status_var.set("状态：已离开聊天室")
        if client is not None:
            threading.Thread(target=client.close, daemon=True).start()
        self._append("*** 已离开聊天室 ***", "system")

    def on_close(self):
        client, self.client = self.client, None
        if client is not None:
            threading.Thread(target=client.close, daemon=True).start()
        self.root.after(120, self.root.destroy)

    # ------------------------------------------------------- 命令行（演示用）
    def _apply_args(self):
        if self.args.nickname:
            self.nick_var.set(self.args.nickname)
            self.root.title("%s · %s" % (APP_TITLE, self.args.nickname))
        if self.args.host:
            self.host_var.set(self.args.host)
        if self.args.port:
            self.port_var.set(str(self.args.port))
        if self.args.auto_connect:
            self.root.after(600, self.on_join)

    def _run_script(self):
        """演示用：进入聊天室后按 "延迟秒数|消息内容" 的顺序自动发送。"""
        for item in self.args.script or []:
            delay_text, _, text = item.partition("|")
            try:
                delay = float(delay_text)
            except ValueError:
                continue
            self.root.after(int(delay * 1000), lambda value=text: self._demo_say(value))

    def _demo_say(self, text):
        self.input_var.set(text)
        self.on_send()


def enable_dpi_awareness():
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="聊天室客户端")
    parser.add_argument("--nickname", default=None)
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--auto-connect", action="store_true", help="启动后自动加入聊天室（演示用）")
    parser.add_argument("--script", action="append", default=None,
                        help='演示用：进入后按 "秒数|消息内容" 自动发送，可重复')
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
