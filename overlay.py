import ctypes
from ctypes import wintypes
import tkinter as tk

import chess

from screen import user32, window_at

TRANSPARENT = "#ff00ff"
OWN_ARROW = "#ffc36a"
PREVIEW_ARROW = "#ff4e59"
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
SWP_SHOW_NOACTIVATE = 0x0040 | 0x0010
WDA_EXCLUDEFROMCAPTURE = 0x00000011

user32.GetWindowLongW.argtypes = (wintypes.HWND, wintypes.INT)
user32.GetWindowLongW.restype = wintypes.LONG
user32.SetWindowLongW.argtypes = (wintypes.HWND, wintypes.INT, wintypes.LONG)
user32.SetWindowLongW.restype = wintypes.LONG
user32.SetWindowDisplayAffinity.argtypes = (wintypes.HWND, wintypes.DWORD)
user32.GetWindowDisplayAffinity.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))


def board_is_visible(handle, rect):
    left, top, right, bottom = rect
    mid_x, mid_y = (left + right) // 2, (top + bottom) // 2
    margin_x = max(4, round((right - left) * 0.016))
    margin_y = max(4, round((bottom - top) * 0.016))
    points = ((left + margin_x, top + margin_y), (right - margin_x, top + margin_y),
              (mid_x, mid_y), (left + margin_x, bottom - margin_y), (right - margin_x, bottom - margin_y))
    return all(window_at(x, y) == handle for x, y in points)


def draw_move_arrow(canvas, start, end, tile, provisional=False):
    x, y = start
    radius = tile * 0.105
    shade = "#491423" if provisional else "#452a1d"
    color = PREVIEW_ARROW if provisional else OWN_ARROW
    offset = tile * 0.035
    canvas.create_line(x, y + offset, end[0], end[1] + offset,
                       fill="#201e25", width=tile * 0.17, capstyle="round", arrow="last",
                       arrowshape=(tile * 0.33, tile * 0.43, tile * 0.21))
    canvas.create_line(*start, *end, fill=shade, width=tile * 0.145, capstyle="round",
                       arrow="last", arrowshape=(tile * 0.32, tile * 0.41, tile * 0.19))
    canvas.create_line(*start, *end, fill=color, width=tile * 0.084, capstyle="round",
                       arrow="last", arrowshape=(tile * 0.30, tile * 0.37, tile * 0.15))
    canvas.create_oval(x - radius, y - radius, x + radius, y + radius,
                       fill=shade, outline=color, width=max(1, tile * 0.038))


class HintOverlay:
    def __init__(self, root):
        self.root = root
        self.window = None
        self.shown = None
        self.capture_excluded = False
        self.provisional = False

    def create_window(self):
        self.window = tk.Toplevel(self.root)
        self.window.withdraw()
        self.window.title("Подсказка ChessScope")
        self.window.overrideredirect(True)
        self.window.attributes("-transparentcolor", TRANSPARENT)
        self.canvas = tk.Canvas(self.window, bg=TRANSPARENT, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.window.update_idletasks()
        self.handle = user32.GetAncestor(self.window.winfo_id(), 2)
        style = user32.GetWindowLongW(self.handle, GWL_EXSTYLE)
        user32.SetWindowLongW(self.handle, GWL_EXSTYLE,
                             style | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        affinity = wintypes.DWORD()
        self.capture_excluded = bool(
            user32.SetWindowDisplayAffinity(self.handle, WDA_EXCLUDEFROMCAPTURE)
            and user32.GetWindowDisplayAffinity(self.handle, ctypes.byref(affinity))
            and affinity.value == WDA_EXCLUDEFROMCAPTURE
        )

    def hide(self):
        if self.shown is not None:
            self.window.withdraw()
            self.shown = None

    def show(self, rect, move, white_bottom, provisional=False):
        state = rect, move, white_bottom
        if self.shown == state and self.provisional == provisional:
            return
        if self.window is None:
            self.create_window()
        left, top, right, bottom = rect
        width, height = right - left, bottom - top
        self.window.geometry(f"{width}x{height}")
        self.canvas.delete("all")

        def center(square):
            row, col = 7 - chess.square_rank(square), chess.square_file(square)
            if not white_bottom:
                row, col = 7 - row, 7 - col
            return (col + 0.5) * width / 8, (row + 0.5) * height / 8

        tile = min(width, height) / 8
        draw_move_arrow(self.canvas, center(move.from_square), center(move.to_square), tile, provisional)
        if self.shown is None:
            self.window.deiconify()
        self.window.update_idletasks()
        user32.SetWindowPos(self.handle, wintypes.HWND(-1), left, top, width, height,
                            SWP_SHOW_NOACTIVATE)
        self.shown = state
        self.provisional = provisional
