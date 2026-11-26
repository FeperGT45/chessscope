import ctypes
from ctypes import wintypes
from queue import SimpleQueue
from threading import Event, Lock, Thread

from screen import user32

BOARD_SHORTCUT = "Ctrl+Alt+B"
AUTOPLAY_SHORTCUT = "Ctrl+Alt+A"
MODIFIERS = 0x0002 | 0x0001 | 0x4000  # Control, Alt, no auto-repeat
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
SHORTCUTS = {1: ("board", "B"), 2: ("autoplay", "A")}

user32.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
user32.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
user32.PeekMessageW.argtypes = (
    ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT,
)
user32.GetMessageW.argtypes = (
    ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT,
)
user32.PostThreadMessageW.argtypes = (
    wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
)


class GlobalHotkeys:
    def __init__(self):
        self.events = SimpleQueue()
        self.stopped = Event()
        self.lock = Lock()
        self.thread_id = None
        Thread(target=self.listen, name="global-hotkeys", daemon=True).start()

    def listen(self):
        message = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)
        registered = {}
        for identifier, (action, key) in SHORTCUTS.items():
            if user32.RegisterHotKey(None, identifier, MODIFIERS, ord(key)):
                registered[identifier] = action
            self.events.put((action, "ready" if identifier in registered else "unavailable"))
        if not registered:
            return
        with self.lock:
            self.thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        try:
            while not self.stopped.is_set() and user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == WM_HOTKEY and message.wParam in registered:
                    self.events.put((registered[message.wParam], "pressed"))
        finally:
            for identifier in registered:
                user32.UnregisterHotKey(None, identifier)
            with self.lock:
                self.thread_id = None

    def close(self):
        self.stopped.set()
        with self.lock:
            if self.thread_id is not None:
                user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)
