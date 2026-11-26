import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import tkinter as tk

from PIL import Image, ImageGrab, ImageTk

from vision import align_board, locate_board


user32 = ctypes.windll.user32
enum_callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = (enum_callback, wintypes.LPARAM)
user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
user32.GetAncestor.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = (wintypes.POINT,)
user32.WindowFromPoint.restype = wintypes.HWND
user32.ClientToScreen.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.POINT))
user32.GetClientRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
user32.SetWindowPos.argtypes = (
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, wintypes.UINT,
)
user32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
for api in (user32.IsWindow, user32.IsWindowVisible, user32.IsIconic, user32.IsHungAppWindow):
    api.argtypes = (wintypes.HWND,)
query_window = ctypes.windll.dwmapi.DwmGetWindowAttribute
query_window.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)


class WindowCaptureError(OSError):
    pass


@dataclass(frozen=True)
class WindowSource:
    handle: int
    pid: int
    title: str


def window_pid(handle):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
    return pid.value


def window_at(x, y):
    handle = user32.WindowFromPoint(wintypes.POINT(x, y))
    return user32.GetAncestor(handle, 2) if handle else None


def foreground_window():
    return user32.GetForegroundWindow()


def restore_foreground(handle):
    if handle and user32.IsWindow(handle) and not user32.IsIconic(handle):
        user32.SetForegroundWindow(handle)


def client_frame(handle):
    if (not handle or not user32.IsWindow(handle) or user32.IsIconic(handle)
            or not user32.IsWindowVisible(handle)):
        return None
    origin, area = wintypes.POINT(), wintypes.RECT()
    if not user32.GetClientRect(handle, ctypes.byref(area)):
        return None
    if not user32.ClientToScreen(handle, ctypes.byref(origin)):
        return None
    return (origin.x, origin.y), (area.right, area.bottom)


def wait_for_window_composition():
    ctypes.windll.dwmapi.DwmFlush()


def list_windows(own_window):
    own_handle = user32.GetAncestor(own_window.winfo_id(), 2)
    windows = []

    @enum_callback
    def add_window(handle, data):
        if handle == own_handle or not user32.IsWindowVisible(handle):
            return True
        length = user32.GetWindowTextLengthW(handle)
        if not length:
            return True
        cloaked = wintypes.DWORD()
        query_window(handle, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if cloaked.value:
            return True
        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(handle, title, len(title))
        text = " ".join(title.value.split())
        if text and text != "Program Manager":
            windows.append(WindowSource(handle, window_pid(handle), text))
        return True

    user32.EnumWindows(add_window, 0)
    return sorted(windows, key=lambda window: window.title.casefold())


def grab_window(source):
    handle = source.handle
    if not user32.IsWindow(handle) or window_pid(handle) != source.pid:
        raise WindowCaptureError("Окно партии закрыто. Выберите другое окно.")
    if user32.IsIconic(handle):
        raise WindowCaptureError("Окно партии свёрнуто. Разверните его для захвата.")
    if not user32.IsWindowVisible(handle) or user32.IsHungAppWindow(handle):
        raise WindowCaptureError("Окно партии сейчас недоступно.")
    try:
        image = ImageGrab.grab(window=handle)
    except OSError as error:
        raise WindowCaptureError("Не удалось получить изображение из окна.") from error
    if not image.width or not image.height or not any(low != high for low, high in image.getextrema()):
        raise WindowCaptureError("Окно даёт пустой снимок. Попробуйте режим «Весь экран».")
    return image


def enable_screen_coordinates():
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))


def grab_board(rect):
    x1, y1, x2, y2 = rect
    padding = max(5, round(max(x2 - x1, y2 - y1) / 35))
    frame = ImageGrab.grab(bbox=(x1 - padding, y1 - padding, x2 + padding, y2 + padding),
                           all_screens=True)
    bounds = (padding, padding, x2 - x1 + padding, y2 - y1 + padding)
    aligned = align_board(frame, bounds)
    a, b, c, d = aligned
    return frame.crop(aligned), (x1 - padding + a, y1 - padding + b,
                                 x1 - padding + c, y1 - padding + d)


class ScreenSelection:
    def __init__(self, root, callback, calibrate=False, source=None):
        if source is None:
            self.origin = (user32.GetSystemMetrics(76), user32.GetSystemMetrics(77))
            self.image = ImageGrab.grab(all_screens=True)
            display = self.image
        else:
            self.origin = (0, 0)
            self.image = grab_window(source)
            display = self.image.copy()
            display.thumbnail(
                (max(240, root.winfo_screenwidth() - 100), max(200, root.winfo_screenheight() - 160)),
                Image.Resampling.LANCZOS,
            )
        self.display_size = display.size
        self.frame_size = self.image.size if source is not None else None
        self.callback = callback
        self.start = None
        self.outline = None

        self.window = tk.Toplevel(root)
        self.window.attributes("-topmost", True)
        instruction = (
            "Обучение темы: обведите область со всей доской · Esc — отмена"
            if calibrate else "Обведите область со всей доской · Esc — отмена"
        )
        if source is None:
            self.window.overrideredirect(True)
            self.window.geometry(f"{display.width}x{display.height}+0+0")
        else:
            self.window.title(f"Выделить доску — {source.title}")
            self.window.configure(bg="#191b20")
            self.window.resizable(False, False)
            self.label = tk.Label(self.window, text=instruction, fg="white", bg="#191b20",
                                  font=("Segoe UI", 11), wraplength=max(220, display.width - 24),
                                  padx=12, pady=9)
            self.label.pack()
        self.canvas = tk.Canvas(self.window, cursor="crosshair", highlightthickness=0,
                                width=display.width, height=display.height)
        self.canvas.pack()
        self.photo = ImageTk.PhotoImage(display, master=self.window)
        self.canvas.create_image(0, 0, image=self.photo, anchor="nw")
        if source is None:
            self.canvas.create_rectangle(18, 18, 750, 67, fill="#191b20", outline="")
            self.instruction_item = self.canvas.create_text(
                34, 42, anchor="w", fill="white", font=("Segoe UI", 13, "bold"),
                text=instruction,
            )
        self.canvas.bind("<ButtonPress-1>", self.begin)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<ButtonRelease-1>", self.finish)
        self.window.bind("<Escape>", lambda event: self.close())
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.update_idletasks()
        if source is None:
            hwnd = user32.GetAncestor(self.window.winfo_id(), 2)
            user32.SetWindowPos(hwnd, wintypes.HWND(-1), *self.origin,
                                display.width, display.height, 0x0040)
        self.window.focus_force()
        self.window.grab_set()

    def begin(self, event):
        self.start = event.x, event.y
        self.outline = self.canvas.create_rectangle(
            event.x, event.y, event.x, event.y, outline="#f2ac6d", width=3
        )

    def drag(self, event):
        if self.outline is not None:
            self.canvas.coords(self.outline, *self.start, event.x, event.y)

    def finish(self, event):
        if self.start is None:
            return
        width, height = self.display_size
        x1, x2 = sorted(round(max(0, min(x, width)) * self.image.width / width)
                        for x in (self.start[0], event.x))
        y1, y2 = sorted(round(max(0, min(y, height)) * self.image.height / height)
                        for y in (self.start[1], event.y))
        if min(x2 - x1, y2 - y1) < 160:
            self.canvas.delete(self.outline)
            self.start = self.outline = None
            return
        try:
            x1, y1, x2, y2 = locate_board(self.image, (x1, y1, x2, y2))
        except ValueError as error:
            self.canvas.delete(self.outline)
            self.start = self.outline = None
            if self.frame_size is None:
                self.canvas.itemconfigure(self.instruction_item, text=str(error))
            else:
                self.label.configure(text=str(error))
            return
        dx, dy = self.origin
        rect = (x1 + dx, y1 + dy, x2 + dx, y2 + dy)
        self.close(rect, self.image.crop((x1, y1, x2, y2)))

    def close(self, rect=None, image=None):
        self.window.destroy()
        self.callback(rect, image, self.frame_size)
