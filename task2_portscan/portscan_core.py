"""任务二：端口扫描（多进程 / 进程池 / 多线程 / 线程池 四种并发实现）。

扫描原理
--------
对 TCP 端口做 connect_ex 探测：能建立连接（返回 0）说明端口开放，
立即被拒绝（返回 10061 / ECONNREFUSED）说明端口关闭，超时说明被过滤。
端口范围 1~65535（端口 0 为保留端口，不参与扫描）。

四种实现
--------
    process     多进程：把端口分段，每段交给一个 multiprocessing.Process
    pool        进程池：multiprocessing.Pool.imap_unordered 分发探测任务
    thread      多线程：把端口分段，每段交给一个 threading.Thread
    threadpool  线程池：concurrent.futures.ThreadPoolExecutor
"""

from __future__ import annotations

import concurrent.futures
import math
import multiprocessing
import queue
import socket
import threading

MODES = ("process", "pool", "thread", "threadpool")
MODE_LABELS = {
    "process": "多进程",
    "pool": "进程池",
    "thread": "多线程",
    "threadpool": "线程池",
}
DEFAULT_TIMEOUT = 0.2
DEFAULT_WORKERS = 200
PROGRESS_STEP_DIVISOR = 100          # 进度回调大约上报 100 次


class ScanError(Exception):
    """扫描参数或扫描过程中的错误。"""


# --------------------------------------------------------------------------
# 探测函数（必须在模块级定义，multiprocessing 的 spawn 才能序列化）
# --------------------------------------------------------------------------
def probe_port(host, port, timeout=DEFAULT_TIMEOUT):
    """探测单个 TCP 端口是否开放。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0
    except OSError:
        return False
    finally:
        sock.close()


def _probe_task(args):
    host, port, timeout = args
    return port if probe_port(host, port, timeout) else None


def _process_chunk_worker(host, ports, timeout, out_queue, stop_event, worker_index):
    """多进程模式：扫描一段端口，把结果和进度写进 mp.Queue。"""
    done = 0
    for port in ports:
        if stop_event.is_set():
            break
        if probe_port(host, port, timeout):
            out_queue.put(("found", port))
        done += 1
        if done % 500 == 0:
            out_queue.put(("progress", 500))
    out_queue.put(("progress", done % 500))
    out_queue.put(("chunk_done", worker_index))


def _bridge_stop(stop_event, mp_stop):
    """把调用方的 threading.Event 转成能跨进程共享的 multiprocessing.Event。"""
    while not mp_stop.is_set():
        if stop_event is not None and stop_event.is_set():
            mp_stop.set()
            return
        mp_stop.wait(0.1)


def _split(seq, parts):
    """把序列切成最多 parts 段。"""
    parts = max(1, min(parts, len(seq)))
    size = int(math.ceil(len(seq) / float(parts)))
    return [seq[i:i + size] for i in range(0, len(seq), size)]


class _Tracker:
    """收集扫描结果、按节流上报进度；所有方法可在任意线程调用。"""

    def __init__(self, total, on_found=None, on_progress=None, stop_event=None):
        self.total = total
        self.on_found = on_found
        self.on_progress = on_progress
        self.stop_event = stop_event
        self.found = []
        self.done = 0
        self.lock = threading.Lock()
        self._last_reported = 0
        self._step = max(1, total // PROGRESS_STEP_DIVISOR)

    def stopped(self):
        return bool(self.stop_event is not None and self.stop_event.is_set())

    def add(self, port):
        with self.lock:
            self.found.append(port)
        if self.on_found is not None:
            self.on_found(port)

    def advance(self, n=1):
        with self.lock:
            self.done += n
            done = self.done
        if self.on_progress is None:
            return
        if done >= self.total or done - self._last_reported >= self._step:
            self._last_reported = done
            self.on_progress(min(done, self.total), self.total)


# --------------------------------------------------------------------------
# 四种并发实现
# --------------------------------------------------------------------------
def _scan_threads(host, ports, workers, timeout, tracker):
    chunks = _split(ports, workers)

    def worker(chunk):
        for port in chunk:
            if tracker.stopped():
                return
            if probe_port(host, port, timeout):
                tracker.add(port)
            tracker.advance(1)

    threads = [threading.Thread(target=worker, args=(chunk,), daemon=True) for chunk in chunks]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


def _probe_chunk(host, chunk, timeout):
    """线程池模式：一次探测一小段端口，返回 (开放端口列表, 已扫描数量)。"""
    opened = [port for port in chunk if probe_port(host, port, timeout)]
    return opened, len(chunk)


def _scan_threadpool(host, ports, workers, timeout, tracker):
    # 每段最多 512 个端口，避免一次性创建 6 万多个 Future 对象
    chunk_size = max(1, min(512, len(ports) // (workers * 4) or 1))
    chunks = [ports[i:i + chunk_size] for i in range(0, len(ports), chunk_size)]
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
    futures = {}
    try:
        futures = {executor.submit(_probe_chunk, host, chunk, timeout): chunk for chunk in chunks}
        for future in concurrent.futures.as_completed(futures):
            opened, done_count = future.result()
            for port in opened:
                tracker.add(port)
            tracker.advance(done_count)
            if tracker.stopped():
                break
    finally:
        executor.shutdown(wait=False)


def _scan_processes(host, ports, workers, timeout, tracker):
    chunks = _split(ports, workers)
    mp_queue = multiprocessing.Queue()
    mp_stop = multiprocessing.Event()
    if tracker.stop_event is not None:
        threading.Thread(target=_bridge_stop, args=(tracker.stop_event, mp_stop), daemon=True).start()
    processes = []
    for index, chunk in enumerate(chunks):
        process = multiprocessing.Process(
            target=_process_chunk_worker,
            args=(host, chunk, timeout, mp_queue, mp_stop, index),
            daemon=True,
        )
        process.start()
        processes.append(process)
    remaining = len(processes)
    while remaining > 0:
        try:
            kind, payload = mp_queue.get(timeout=0.2)
        except queue.Empty:
            if all(not p.is_alive() for p in processes):
                break
            continue
        except (EOFError, OSError):
            break
        if kind == "found":
            tracker.add(payload)
        elif kind == "progress":
            tracker.advance(payload)
        elif kind == "chunk_done":
            remaining -= 1
    for process in processes:
        process.join(timeout=1.0)
        if process.is_alive():
            process.terminate()
    if tracker.stopped():
        mp_stop.set()


def _scan_pool(host, ports, workers, timeout, tracker):
    pool = multiprocessing.Pool(processes=max(1, min(workers, len(ports) or 1)))
    try:
        tasks = [(host, port, timeout) for port in ports]
        iterator = pool.imap_unordered(_probe_task, tasks, chunksize=16)
        for result in iterator:
            if result is not None:
                tracker.add(result)
            tracker.advance(1)
            if tracker.stopped():
                break
    finally:
        if tracker.stopped():
            pool.terminate()
        else:
            pool.close()
        pool.join()


# --------------------------------------------------------------------------
# 对外入口
# --------------------------------------------------------------------------
def scan_ports(host, start, end, mode="threadpool", workers=DEFAULT_WORKERS,
               timeout=DEFAULT_TIMEOUT, on_found=None, on_progress=None, stop_event=None):
    """扫描 host 的 [start, end] 端口，返回升序的开放端口列表。

    参数
        host          目标主机（域名或 IP）
        start, end    端口范围，0 ≤ start ≤ end ≤ 65535（端口 0 不扫描）
        mode          process / pool / thread / threadpool
        workers       并发数
        timeout       单个端口的连接超时（秒）
        on_found(p)   发现开放端口时回调（可能在后台线程中触发）
        on_progress(done, total)  进度回调
        stop_event    threading.Event，置位后尽快停止
    """
    if mode not in MODES:
        raise ScanError("不支持的并发方式：%s" % mode)
    if not isinstance(start, int) or not isinstance(end, int):
        raise ScanError("端口范围必须是整数")
    if start < 0 or end > 65535 or start > end:
        raise ScanError("端口范围非法：需满足 0 ≤ 起始 ≤ 结束 ≤ 65535")
    workers = max(1, int(workers))
    timeout = max(0.01, float(timeout))
    ports = list(range(max(1, start), end + 1))
    if not ports:
        return []
    tracker = _Tracker(len(ports), on_found=on_found, on_progress=on_progress, stop_event=stop_event)
    if mode == "thread":
        _scan_threads(host, ports, workers, timeout, tracker)
    elif mode == "threadpool":
        _scan_threadpool(host, ports, workers, timeout, tracker)
    elif mode == "process":
        _scan_processes(host, ports, workers, timeout, tracker)
    else:
        _scan_pool(host, ports, workers, timeout, tracker)
    return sorted(set(tracker.found))


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 4:
        print("用法：python portscan_core.py <主机> <起始端口> <结束端口> [mode]")
        raise SystemExit(1)
    host_arg, start_arg, end_arg = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    mode_arg = sys.argv[4] if len(sys.argv) > 4 else "threadpool"
    found_ports = scan_ports(host_arg, start_arg, end_arg, mode=mode_arg,
                             on_found=lambda p: print("开放:", p, flush=True))
    print("完成，开放端口：", found_ports)
