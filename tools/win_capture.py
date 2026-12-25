"""按窗口标题抓图的工具（Windows，仅用标准库）。

原理：PrintWindow(hwnd, memDC, PW_RENDERFULLCONTENT) 让目标窗口把自己画到内存
位图里，因此抓图与屏幕坐标、DPI 缩放、窗口是否被遮挡都无关；再用 DWM 的
"扩展边框"把窗口四周不可见的阴影裁掉，最后用手写的 PNG 编码器存盘。
"""

from __future__ import annotations

import ctypes
import struct
import sys
import zlib
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
try:
    dwmapi = ctypes.WinDLL("dwmapi")
except OSError:                                  # 极少数精简系统没有 dwmapi
    dwmapi = None

user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.GetWindowDC.argtypes = [wintypes.HWND]
user32.GetWindowDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
user32.PrintWindow.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]

gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.GetDIBits.argtypes = [
    wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
    ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT,
]
gdi32.GetDIBits.restype = ctypes.c_int
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]

PW_RENDERFULLCONTENT = 2
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DIB_RGB_COLORS = 0


def _enable_dpi_awareness():
    """本进程声明 DPI 感知，否则 GetWindowRect 返回的是被缩放过的坐标，
    与 PrintWindow 的物理像素位图对不上（表现为缺标题栏、右下黑边）。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)      # 每显示器 DPI 感知
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


_enable_dpi_awareness()


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def find_window(title):
    """按精确标题查找窗口句柄，找不到返回 0。"""
    return user32.FindWindowW(None, title) or 0


def _rect(hwnd):
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise OSError("无法读取窗口位置")
    return rect


def _crop_box(hwnd):
    """返回需要裁掉的四周边框：(left, top, width, height)，取自 DWM 可见边框。"""
    rect = _rect(hwnd)
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if dwmapi is None:
        return 0, 0, width, height
    visible = wintypes.RECT()
    result = dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd), DWMWA_EXTENDED_FRAME_BOUNDS,
        ctypes.byref(visible), ctypes.sizeof(visible),
    )
    if result != 0:
        return 0, 0, width, height
    left = max(visible.left - rect.left, 0)
    top = max(visible.top - rect.top, 0)
    box_w = min(visible.right - visible.left, width - left)
    box_h = min(visible.bottom - visible.top, height - top)
    if box_w <= 0 or box_h <= 0:
        return 0, 0, width, height
    return left, top, box_w, box_h


def grab_bgra(hwnd):
    """把窗口画进内存位图，返回 (bgra 字节, 宽, 高, 行字节数)。"""
    rect = _rect(hwnd)
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if width <= 0 or height <= 0:
        raise OSError("窗口尺寸无效")
    window_dc = user32.GetWindowDC(wintypes.HWND(hwnd))
    mem_dc = gdi32.CreateCompatibleDC(window_dc)
    bitmap = gdi32.CreateCompatibleBitmap(window_dc, width, height)
    try:
        gdi32.SelectObject(mem_dc, bitmap)
        user32.PrintWindow(wintypes.HWND(hwnd), mem_dc, PW_RENDERFULLCONTENT)
        info = BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        info.bmiHeader.biWidth = width
        info.bmiHeader.biHeight = -height         # 负数表示自上而下存储
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        info.bmiHeader.biCompression = 0          # BI_RGB
        buffer = ctypes.create_string_buffer(width * height * 4)
        lines = gdi32.GetDIBits(mem_dc, bitmap, 0, height, buffer,
                                ctypes.byref(info), DIB_RGB_COLORS)
        if not lines:
            raise OSError("GetDIBits 失败")
        return buffer.raw, width, height
    finally:
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(wintypes.HWND(hwnd), window_dc)


def write_png(path, width, height, rows):
    """把若干行 RGB(RGB...) 字节写成 PNG（8 位真彩色）。"""
    raw = bytearray()
    for row in rows:
        raw.append(0)                             # 每行第 0 个字节是过滤方式 None
        raw += row

    def chunk(tag, payload):
        return (struct.pack(">I", len(payload)) + tag + payload +
                struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    with open(path, "wb") as handle:
        handle.write(b"\x89PNG\r\n\x1a\n")
        handle.write(chunk(b"IHDR", header))
        handle.write(chunk(b"IDAT", zlib.compress(bytes(raw), 6)))
        handle.write(chunk(b"IEND", b""))


def _pixel_is_black(row, column):
    offset = column * 3
    return row[offset] == 0 and row[offset + 1] == 0 and row[offset + 2] == 0


def _trim_black_borders(rows, width, limit=80):
    """PrintWindow 有时在位图边缘留下纯黑填充：按像素逐行/逐列裁掉。"""
    height = len(rows)
    if not height or not width:
        return rows

    top = 0
    while top < height and top < limit and not any(rows[top]):
        top += 1
    bottom = height - 1
    while bottom > top and (height - 1 - bottom) < limit and not any(rows[bottom]):
        bottom -= 1
    rows = rows[top:bottom + 1]

    left = 0
    while left < width and left < limit and all(_pixel_is_black(row, left) for row in rows):
        left += 1
    right = width - 1
    while right > left and (width - 1 - right) < limit and all(_pixel_is_black(row, right) for row in rows):
        right -= 1
    if left == 0 and right == width - 1:
        return rows
    return [row[left * 3:(right + 1) * 3] for row in rows]


def capture_window(hwnd, path):
    """抓取窗口（含标题栏）并保存为 PNG，返回图片尺寸。"""
    data, width, height = grab_bgra(hwnd)
    left, top, crop_w, crop_h = _crop_box(hwnd)
    stride = width * 4
    rows = []
    for y in range(top, top + crop_h):
        line = data[y * stride + left * 4: y * stride + (left + crop_w) * 4]
        row = bytearray(crop_w * 3)
        row[0::3] = line[2::4]                    # B -> R 位置
        row[1::3] = line[1::4]                    # G
        row[2::3] = line[0::4]                    # R -> B 位置
        rows.append(bytes(row))
    rows = _trim_black_borders(rows, crop_w)
    final_h = len(rows)
    final_w = len(rows[0]) // 3 if rows else 0
    write_png(path, final_w, final_h, rows)
    return final_w, final_h


def capture_by_title(title, path):
    hwnd = find_window(title)
    if not hwnd:
        raise LookupError("找不到标题为 %r 的窗口" % title)
    return capture_window(hwnd, path)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("用法：python win_capture.py <窗口标题> <输出文件.png>")
        raise SystemExit(2)
    size = capture_by_title(sys.argv[1], sys.argv[2])
    print("已保存 %s %s" % (sys.argv[2], size))
