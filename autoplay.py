import ctypes
from ctypes import wintypes

import chess

from screen import foreground_window, user32, window_at

LEFT_DOWN = 0x0002
LEFT_UP = 0x0004
ABSOLUTE_MOVE = 0x0001 | 0x2000 | 0x4000 | 0x8000
DRAG_STEPS = 5


class MouseInput(ctypes.Structure):
    _fields_ = (("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", wintypes.WPARAM))


class Input(ctypes.Structure):
    _fields_ = (("type", wintypes.DWORD), ("mouse", MouseInput))


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(Input), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
user32.GetAsyncKeyState.restype = ctypes.c_short


def send_mouse(flags, dx=0, dy=0):
    event = Input(0, MouseInput(dx=dx, dy=dy, flags=flags))
    return user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(event)) == 1


def move_pointer(x, y):
    left, top = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
    width, height = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
    x, y = x - left, y - top
    if not (0 <= x < width and 0 <= y < height):
        return False
    return send_mouse(ABSOLUTE_MOVE, (2 * x + 1) * 32768 // width,
                      (2 * y + 1) * 32768 // height)


def input_busy():
    return any(user32.GetAsyncKeyState(key) & 0x8000 for key in (0x01, 0x02, 0x04, 0x10, 0x11, 0x12))


def square_center(rect, square, white_bottom):
    left, top, right, bottom = rect
    file = chess.square_file(square)
    rank = 7 - chess.square_rank(square)
    if not white_bottom:
        file, rank = 7 - file, 7 - rank
    return (round(left + (file + 0.5) * (right - left) / 8),
            round(top + (rank + 0.5) * (bottom - top) / 8))


class MouseDrag:
    def __init__(self, root):
        self.root = root
        self.timer = None
        self.held = False
        self.active = False

    def start(self, handle, start, end, finished):
        if self.active or self.held or foreground_window() != handle:
            return False
        if input_busy():
            return False
        if window_at(*start) != handle or window_at(*end) != handle:
            return False
        if not move_pointer(*start):
            return False
        self.handle = handle
        self.finished = finished
        self.points = [tuple(round(a + (b - a) * step / DRAG_STEPS) for a, b in zip(start, end))
                       for step in range(DRAG_STEPS + 1)]
        self.index = 0
        self.active = True
        self.timer = self.root.after(16, self.step)
        return True

    def step(self):
        self.timer = None
        cursor = wintypes.POINT()
        previous = self.points[max(0, self.index - 1)]
        target = self.points[self.index] if self.index < len(self.points) else self.points[-1]
        if (foreground_window() != self.handle or window_at(*target) != self.handle
                or not user32.GetCursorPos(ctypes.byref(cursor))
                or max(abs(cursor.x - previous[0]), abs(cursor.y - previous[1])) > 3):
            self.complete(False)
            return
        if self.index == 0:
            self.held = send_mouse(LEFT_DOWN)
            if not self.held:
                self.complete(False)
                return
        elif self.index == len(self.points):
            self.complete(True)
            return
        elif not move_pointer(*target):
            self.complete(False)
            return
        self.index += 1
        self.timer = self.root.after(20 if self.index == len(self.points) else 13, self.step)

    def complete(self, success):
        released = self.cancel(return_to_origin=not success)
        self.finished(success and released)

    def cancel(self, return_to_origin=True):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.held and return_to_origin:
            cursor = wintypes.POINT()
            last = self.points[max(0, self.index - 1)]
            if (user32.GetCursorPos(ctypes.byref(cursor)) and (cursor.x, cursor.y) == last
                    and window_at(*last) == self.handle and window_at(*self.points[0]) == self.handle):
                move_pointer(*self.points[0])
        released = not self.held or send_mouse(LEFT_UP)
        self.held = not released
        self.active = False
        return released
