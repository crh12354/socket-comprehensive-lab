"""端口扫描器 —— 图形界面（多进程 / 进程池 / 多线程 / 线程池）。

运行：python portscan_gui.py
      python portscan_gui.py --host 127.0.0.1 --start 1 --end 65535 --mode threadpool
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

import portscan_core
from portscan_core import ScanError

APP_TITLE = "端口扫描器"
UI_FONT = ("Microsoft YaHei UI", 10)
COLOR_OK = "#1a7f37"
COLOR_BAD = "#c62828"


class ScannerApp:
    def __init__(self, root, args):
        self.root = root
        self.args = args
        self.events = queue.Queue()
        self.stop_event = None
        self.worker = None
        self.busy = False
        self.started_at = 0.0
        self.found = []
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
        style.configure("TRadiobutton", font=UI_FONT)
        style.configure("TLabelframe.Label", font=UI_FONT)

        main = ttk.Frame(self.root, padding=12)
        main.pack(fill=tk.BOTH, expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(4, weight=1)

        # 1) 目标
        target = ttk.LabelFrame(main, text=" 扫描目标 ", padding=12)
        target.grid(row=0, column=0, sticky="ew")
        ttk.Label(target, text="目标主机：").grid(row=0, column=0, sticky="w")
        self.host_var = tk.StringVar(value="127.0.0.1")
        ttk.Entry(target, textvariable=self.host_var, width=18, font=UI_FONT).grid(row=0, column=1, sticky="w")
        ttk.Label(target, text="端口范围：").grid(row=0, column=2, sticky="w", padx=(16, 0))
        self.start_var = tk.StringVar(value="1")
        ttk.Entry(target, textvariable=self.start_var, width=7, font=UI_FONT).grid(row=0, column=3, sticky="w")
        ttk.Label(target, text="~").grid(row=0, column=4, padx=4)
        self.end_var = tk.StringVar(value="65535")
        ttk.Entry(target, textvariable=self.end_var, width=7, font=UI_FONT).grid(row=0, column=5, sticky="w")
        ttk.Label(target, text="（全端口 1-65535）", foreground="#666666").grid(
            row=0, column=6, sticky="w", padx=(8, 0)
        )

        # 2) 并发方式
        options = ttk.LabelFrame(main, text=" 并发方式 ", padding=12)
        options.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        self.mode_var = tk.StringVar(value="threadpool")
        for index, mode in enumerate(portscan_core.MODES):
            ttk.Radiobutton(options, text=portscan_core.MODE_LABELS[mode], value=mode,
                            variable=self.mode_var).grid(row=0, column=index, padx=(0, 16), sticky="w")
        ttk.Label(options, text="并发数：").grid(row=0, column=4, sticky="w", padx=(16, 0))
        self.workers_var = tk.StringVar(value=str(portscan_core.DEFAULT_WORKERS))
        ttk.Entry(options, textvariable=self.workers_var, width=7, font=UI_FONT).grid(row=0, column=5)
        ttk.Label(options, text="单端口超时(秒)：").grid(row=0, column=6, sticky="w", padx=(16, 0))
        self.timeout_var = tk.StringVar(value=str(portscan_core.DEFAULT_TIMEOUT))
        ttk.Entry(options, textvariable=self.timeout_var, width=6, font=UI_FONT).grid(row=0, column=7)

        # 3) 操作与进度
        control = ttk.Frame(main)
        control.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        control.columnconfigure(2, weight=1)
        self.start_btn = ttk.Button(control, text="开始扫描", command=self.on_start)
        self.start_btn.grid(row=0, column=0, sticky="w")
        self.stop_btn = ttk.Button(control, text="停止扫描", command=self.on_stop, state=tk.DISABLED)
        self.stop_btn.grid(row=0, column=1, sticky="w", padx=(8, 0))
        self.progress = ttk.Progressbar(control, orient="horizontal", mode="determinate", maximum=100, value=0)
        self.progress.grid(row=0, column=2, sticky="ew", padx=(14, 0))
        self.progress_var = tk.StringVar(value="0 / 0")
        ttk.Label(control, textvariable=self.progress_var, width=16, anchor="e").grid(row=0, column=3, padx=(8, 0))

        self.status_var = tk.StringVar(value="未开始扫描")
        ttk.Label(main, textvariable=self.status_var).grid(row=3, column=0, sticky="w", pady=(8, 0))

        # 4) 结果
        result_box = ttk.LabelFrame(main, text=" 开放的端口 ", padding=8)
        result_box.grid(row=4, column=0, sticky="nsew", pady=(10, 0))
        result_box.rowconfigure(0, weight=1)
        result_box.columnconfigure(0, weight=1)
        self.result_text = ScrolledText(result_box, height=14, wrap="word", state=tk.DISABLED,
                                        font=("Microsoft YaHei UI", 10), relief="flat", borderwidth=0)
        self.result_text.grid(row=0, column=0, sticky="nsew")

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ------------------------------------------------------------- 工具方法
    def _append_result(self, text):
        self.result_text.configure(state=tk.NORMAL)
        self.result_text.insert(tk.END, text + "\n")
        self.result_text.see(tk.END)
        self.result_text.configure(state=tk.DISABLED)

    def _on_found(self, port):
        self.events.put(("found", port))

    def _on_progress(self, done, total):
        self.events.put(("progress", (done, total)))

    # -------------------------------------------------------------- 事件泵
    def _drain_events(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                self._dispatch(kind, payload)
        except queue.Empty:
            pass
        if self.root.winfo_exists():
            self.root.after(60, self._drain_events)

    def _dispatch(self, kind, payload):
        if kind == "found":
            self.found.append(payload)
            self._append_result("%5d  开放" % payload)
        elif kind == "progress":
            done, total = payload
            self.progress.configure(maximum=max(total, 1), value=done)
            self.progress_var.set("%d / %d" % (done, total))
        elif kind == "done":
            found, elapsed, stopped = payload
            self.busy = False
            self.start_btn.configure(state=tk.NORMAL)
            self.stop_btn.configure(state=tk.DISABLED)
            if stopped:
                self.status_var.set("已停止：扫描了 %.1f 秒，发现 %d 个开放端口" % (elapsed, len(found)))
            else:
                self.status_var.set("扫描完成：开放 %d 个端口，耗时 %.2f 秒" % (len(found), elapsed))
            print("[demo] %s found=%s elapsed=%.2f" % ("stopped" if stopped else "done", found, elapsed),
                  flush=True)
            if found:
                self._append_result("—— 共 %d 个开放端口：%s" % (len(found), ", ".join(map(str, found))))
            else:
                self._append_result("—— 未发现开放端口")
        elif kind == "error":
            self.busy = False
            self.start_btn.configure(state=tk.NORMAL)
            self.stop_btn.configure(state=tk.DISABLED)
            self.status_var.set("出错：%s" % payload)
            self._append_result("[错误] %s" % payload)

    # --------------------------------------------------------------- 动作
    def on_start(self):
        if self.busy:
            return
        host = self.host_var.get().strip()
        if not host:
            self.status_var.set("请填写目标主机")
            return
        try:
            start = int(self.start_var.get())
            end = int(self.end_var.get())
            workers = int(self.workers_var.get())
            timeout = float(self.timeout_var.get())
        except ValueError:
            self.status_var.set("起始/结束端口、并发数、超时必须是数字")
            return
        if start < 0 or end > 65535 or start > end:
            self.status_var.set("端口范围非法：需满足 0 ≤ 起始 ≤ 结束 ≤ 65535")
            return
        mode = self.mode_var.get()
        self.busy = True
        self.found = []
        self.start_btn.configure(state=tk.DISABLED)
        self.stop_btn.configure(state=tk.NORMAL)
        self.progress.configure(value=0)
        self.progress_var.set("0 / %d" % max(0, end - max(1, start) + 1))
        self.result_text.configure(state=tk.NORMAL)
        self.result_text.delete("1.0", tk.END)
        self.result_text.configure(state=tk.DISABLED)
        self.status_var.set(
            "正在扫描 %s 的 %d-%d 端口（%s，并发 %d，超时 %.2f 秒）…"
            % (host, start, end, portscan_core.MODE_LABELS[mode], workers, timeout)
        )
        self.started_at = time.time()
        self.stop_event = threading.Event()
        self.worker = threading.Thread(
            target=self._run_scan,
            args=(host, start, end, mode, workers, timeout),
            daemon=True,
        )
        self.worker.start()

    def _run_scan(self, host, start, end, mode, workers, timeout):
        try:
            found = portscan_core.scan_ports(
                host, start, end, mode=mode, workers=workers, timeout=timeout,
                on_found=self._on_found, on_progress=self._on_progress, stop_event=self.stop_event,
            )
        except ScanError as exc:
            self.events.put(("error", str(exc)))
            return
        except Exception as exc:                     # noqa: BLE001
            self.events.put(("error", "未知错误：%s" % exc))
            return
        self.events.put(("done", (found, time.time() - self.started_at, self.stop_event.is_set())))

    def on_stop(self):
        if self.stop_event is not None and self.busy:
            self.stop_event.set()
            self.stop_btn.configure(state=tk.DISABLED)
            self.status_var.set("正在停止…")

    def on_close(self):
        if self.stop_event is not None:
            self.stop_event.set()
        self.root.destroy()

    # ------------------------------------------------------- 命令行（演示用）
    def _apply_args(self):
        if self.args.host:
            self.host_var.set(self.args.host)
        if self.args.start is not None:
            self.start_var.set(str(self.args.start))
        if self.args.end is not None:
            self.end_var.set(str(self.args.end))
        if self.args.mode:
            self.mode_var.set(self.args.mode)
        if self.args.workers:
            self.workers_var.set(str(self.args.workers))
        if self.args.timeout:
            self.timeout_var.set(str(self.args.timeout))
        if self.args.auto_scan:
            self.root.after(600, self.on_start)


def enable_dpi_awareness():
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="端口扫描器")
    parser.add_argument("--host", default=None)
    parser.add_argument("--start", type=int, default=None)
    parser.add_argument("--end", type=int, default=None)
    parser.add_argument("--mode", choices=portscan_core.MODES, default=None)
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--timeout", type=float, default=None)
    parser.add_argument("--auto-scan", action="store_true", help="启动后自动开始扫描（演示用）")
    parser.add_argument("--geometry", default=None)
    parser.add_argument("--dpi-aware", action="store_true")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.dpi_aware:
        enable_dpi_awareness()
    root = tk.Tk()
    ScannerApp(root, args)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
