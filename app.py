from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import re
from threading import Event
from time import monotonic
import tkinter as tk
from tkinter import ttk
from zipfile import BadZipFile

import chess
from PIL import Image, ImageTk

from engine import Stockfish
from autoplay import MouseDrag, input_busy, square_center
from hotkey import AUTOPLAY_SHORTCUT, BOARD_SHORTCUT, GlobalHotkeys
from overlay import HintOverlay, OWN_ARROW, PREVIEW_ARROW, board_is_visible, draw_move_arrow
from screen import (
    ScreenSelection, WindowCaptureError, WindowSource, client_frame, enable_screen_coordinates,
    foreground_window, grab_board, grab_window, list_windows, restore_foreground,
    wait_for_window_composition, window_at, window_pid,
)
from vision import (
    AmbiguousCapture, Recognizer, align_board, capture_position, continue_capture, follow_position,
    highlighted_move, oriented_layout, screen_order, sprite, SYMBOLS,
)

BG = "#18191d"
PANEL = "#24262c"
TEXT = "#f5eee2"
MUTED = "#bdb4a8"
ACCENT = "#f2ac6d"
LIGHT = "#ecd8b7"
DARK = "#a27b61"
LEVELS = {"Быстро · 1 сек": 1, "Точно · 3 сек": 3, "Глубоко · 6 сек": 6}
WHITE, BLACK = "Белые", "Чёрные"
AUTO_BOTTOM = "Авто"
LIKE_BOTTOM = "Как снизу"
OPPONENT_SEARCH_SECONDS = 0.22
TRACK_INTERVAL_MS = 135
CONFIRM_INTERVAL_MS = 70
UNCLEAR_SECONDS = 0.45
ENGINE_POLL_MS = 35
OVERLAY_POLL_MS = 50
FORECAST_ACCENT = "#65ddff"
DEFAULT_THEME = "Стандартная (Cburnett)"
THEME_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ChessScope" / "Themes"
THEME_PATTERN = r"[\w -]{1,32}"


def training_position(value):
    if "/" in value:
        board = chess.Board(value)
    else:
        board = chess.Board()
        for san in re.sub(r"\d+\.(?:\.\.)?", " ", value).split():
            move = board.parse_san(san)
            if not move:
                raise ValueError("Нужен обычный шахматный ход.")
            board.push(move)
    if not board.is_valid():
        raise ValueError("Недопустимая шахматная позиция.")
    return board


class BoardView(tk.Canvas):
    def __init__(self, parent, **kwargs):
        super().__init__(parent, bg=BG, highlightthickness=0, **kwargs)
        self.board = chess.Board()
        self.white_bottom = True
        self.move = None
        self.provisional = False
        self.selected = None
        self.sources = {symbol: sprite(symbol) for symbol in SYMBOLS}
        self.images = {}
        self.tile = 0
        self.offset = (0, 0)
        self.bind("<Configure>", self.draw)

    def display(self, board, white_bottom, move=None, selected=None, provisional=False):
        self.board, self.white_bottom = board, white_bottom
        self.move, self.selected = move, selected
        self.provisional = provisional
        self.draw()

    def draw(self, event=None):
        tile = min(self.winfo_width(), self.winfo_height()) // 8
        if tile < 10:
            return
        if self.tile != tile:
            self.images = {
                symbol: ImageTk.PhotoImage(image.resize((tile, tile), Image.Resampling.LANCZOS))
                for symbol, image in self.sources.items()
            }
        self.tile = tile
        x0 = (self.winfo_width() - tile * 8) // 2
        y0 = (self.winfo_height() - tile * 8) // 2
        self.offset = x0, y0
        self.delete("all")
        centers = {}
        for i, square in enumerate(screen_order(self.white_bottom)):
            row, col = divmod(i, 8)
            x, y = x0 + col * tile, y0 + row * tile
            base = DARK if (row + col) % 2 else LIGHT
            color = "#dcb15b" if square == self.selected else base
            self.create_rectangle(x, y, x + tile, y + tile, fill=color, width=0)
            centers[square] = (x + tile / 2, y + tile / 2)
            piece = self.board.piece_at(square)
            if piece:
                self.create_image(x, y, anchor="nw", image=self.images[piece.symbol()])
            label_color = LIGHT if base == DARK else "#624934"
            if col == 0:
                self.create_text(x + 3, y + 1, anchor="nw", fill=label_color,
                                 font=("Segoe UI", 8, "bold"), text=chess.square_rank(square) + 1)
            if row == 7:
                self.create_text(x + tile - 3, y + tile - 1, anchor="se", fill=label_color,
                                 font=("Segoe UI", 8, "bold"),
                                 text=chess.FILE_NAMES[chess.square_file(square)])
        if self.move:
            start, end = centers[self.move.from_square], centers[self.move.to_square]
            draw_move_arrow(self, start, end, tile, self.provisional)

    def square_at(self, x, y):
        if not self.tile:
            return None
        col = (x - self.offset[0]) // self.tile
        row = (y - self.offset[1]) // self.tile
        if 0 <= row < 8 and 0 <= col < 8:
            return screen_order(self.white_bottom)[row * 8 + col]
        return None


class ChessScope:
    def __init__(self, root):
        self.root = root
        self.recognizer = Recognizer()
        self.engines = {False: Stockfish(lines=1), True: Stockfish(threads=2, hash_mb=32, lines=1)}
        self.workers = {opponent: ThreadPoolExecutor(max_workers=1) for opponent in self.engines}
        self.engines_warming = False
        self.jobs = {}
        self.search_updates = SimpleQueue()
        self.version = 0
        self.queued = False
        self.rect = None
        self.overlay_rect = None
        self.desktop_anchor = None
        self.hint_overlay = HintOverlay(root)
        self.mouse_drag = MouseDrag(root)
        self.autoplay_attempt = None
        self.window_source = None
        self.source_frame_size = None
        self.capturing = False
        self.pending_layout = None
        self.frame_cache = None
        self.bootstrap = None
        self.tracking_out_of_sync = False
        self.follow_requested = True
        self.white_bottom = True
        self.orientation_known = False
        self.unclear_frames = 0
        self.unclear_started = 0.0
        self.position_ready = False
        self.new_game_detected = False
        self.outcome_message = None
        self.board = chess.Board()
        self.lines = []
        self.provisional = False
        self.demo = None

        self.side = tk.StringVar(value=AUTO_BOTTOM)
        self.bottom = tk.StringVar(value=AUTO_BOTTOM)
        self.player = tk.StringVar(value=LIKE_BOTTOM)
        self.mode = tk.StringVar(value=next(iter(LEVELS)))
        self.auto = tk.BooleanVar(value=False)
        self.autoplay = tk.BooleanVar(value=False)
        self.autoplay_note = tk.StringVar()
        self.on_board = tk.BooleanVar(value=True)
        self.fast_arrows = tk.BooleanVar(value=True)
        self.fen = tk.StringVar(value=self.board.fen())
        self.notice = tk.StringVar(value="Выберите окно партии или выделите доску прямо на экране.")
        self.position = tk.StringVar()
        self.engine_status = tk.StringVar(value="Stockfish 19 · NNUE")
        self.title_move = tk.StringVar(value="—")
        self.move_squares = tk.StringVar()
        self.source_caption = tk.StringVar(value="Весь экран")
        self.theme = tk.StringVar(value=DEFAULT_THEME)
        self.restore_theme()
        self.build()
        self.clear_analysis()
        self.hotkey = GlobalHotkeys()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(55, self.poll_hotkey)
        root.after(ENGINE_POLL_MS, self.poll_engine)
        root.after(TRACK_INTERVAL_MS, self.track)
        root.after(OVERLAY_POLL_MS, self.update_overlay)
        root.after(150, self.warmup_engines)

    def build(self):
        root = self.root
        root.title("ChessScope — анализ шахмат")
        root.configure(bg=BG)
        root.geometry("990x800")
        root.minsize(890, 710)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("TCombobox", padding=5, fieldbackground=PANEL,
                        foreground=TEXT, background=PANEL, arrowcolor=ACCENT)
        style.map("TCombobox", fieldbackground=[("readonly", PANEL)],
                  foreground=[("readonly", TEXT)], selectbackground=[("readonly", PANEL)],
                  selectforeground=[("readonly", TEXT)])
        root.option_add("*TCombobox*Listbox.background", PANEL)
        root.option_add("*TCombobox*Listbox.foreground", TEXT)

        outer = tk.Frame(root, bg=BG, padx=26, pady=20)
        outer.pack(expand=True, fill="both")
        header = tk.Frame(outer, bg=BG)
        header.pack(fill="x", pady=(0, 15))
        self.label(header, "ChessScope", size=27, bold=True).pack(side="left")
        self.label(header, variable=self.engine_status, color=ACCENT).pack(side="right")

        controls = tk.Frame(outer, bg=PANEL, padx=13, pady=11)
        controls.pack(fill="x", pady=(0, 11))
        source_row = tk.Frame(controls, bg=PANEL)
        source_row.pack(fill="x", pady=(0, 9))
        self.label(source_row, "Источник партии", bg=PANEL, bold=True).pack(side="left", padx=(0, 10))
        self.button(source_row, "Выбрать окно", self.choose_window).pack(side="left")
        self.label(source_row, variable=self.source_caption, bg=PANEL,
                   color=MUTED).pack(side="left", padx=(10, 0))
        self.button(source_row, "Учебная доска", self.open_demo).pack(side="right")
        tk.Checkbutton(
            source_row, text="Стрелка поверх доски", variable=self.on_board,
            bg=PANEL, fg=TEXT, activebackground=PANEL, activeforeground=TEXT,
            selectcolor=BG, font=("Segoe UI", 10), cursor="hand2", highlightthickness=0,
        ).pack(side="right", padx=(0, 12))

        board_row = tk.Frame(controls, bg=PANEL)
        board_row.pack(fill="x")
        self.capture_button = self.button(board_row, "Выделить доску", self.start_capture, primary=True)
        self.capture_button.pack(side="left")
        self.button(board_row, "Считать заново", self.read_again).pack(side="left", padx=(8, 15))
        self.theme_box = self.combo(board_row, "Тема фигур", self.theme, self.theme_names(),
                                    22, self.change_theme, bg=PANEL)
        self.button(board_row, "Обучить тему", self.teach_theme).pack(side="left")

        options = tk.Frame(outer, bg=BG)
        options.pack(fill="x", pady=(0, 12))
        self.combo(options, "Чей ход на снимке", self.side, (AUTO_BOTTOM, WHITE, BLACK), 8,
                   self.source_changed)
        self.combo(options, "Цвет снизу", self.bottom, (AUTO_BOTTOM, WHITE, BLACK), 8,
                   self.orientation_changed)
        self.combo(options, "Анализ", self.mode, tuple(LEVELS), 15,
                   self.change_analysis_level)
        tk.Checkbutton(
            options, text="Следить за ходами", variable=self.auto, command=self.toggle_auto,
            bg=BG, fg=TEXT, activebackground=BG, activeforeground=TEXT, selectcolor=PANEL,
            font=("Segoe UI", 10), cursor="hand2", highlightthickness=0,
        ).pack(side="right")

        status_bar = tk.Frame(outer, bg=PANEL, padx=12, pady=6)
        status_bar.pack(fill="x", pady=(0, 10))
        self.autoplay_check = tk.Checkbutton(
            status_bar, text="Автоигра", variable=self.autoplay, command=self.toggle_autoplay,
            bg=PANEL, fg=ACCENT, activebackground=PANEL, activeforeground=TEXT,
            selectcolor=BG, font=("Segoe UI", 10, "bold"), cursor="hand2", highlightthickness=0,
        )
        self.autoplay_check.pack(side="right", padx=(10, 0))
        status_text = tk.Frame(status_bar, bg=PANEL)
        status_text.pack(side="left", fill="x", expand=True)
        self.label(status_text, variable=self.notice, size=10, bg=PANEL, wraplength=625).pack(anchor="w")
        self.autoplay_note_label = self.label(status_text, variable=self.autoplay_note, size=10,
                                             bg=PANEL, color=ACCENT, wraplength=625)
        content = tk.Frame(outer, bg=BG)
        content.pack(fill="both", expand=True)
        self.preview = BoardView(content, width=495, height=490)
        self.preview.pack(side="left", fill="both", expand=True)
        analysis = tk.Frame(content, bg=PANEL, width=320, padx=17, pady=11)
        analysis.pack(side="right", fill="y", padx=(17, 0))
        analysis.pack_propagate(False)
        analysis_header = tk.Frame(analysis, bg=PANEL)
        analysis_header.pack(fill="x")
        self.hint_title = self.label(analysis_header, "Лучший ход", color=ACCENT, size=10, bold=True, bg=PANEL)
        self.hint_title.pack(side="left")
        player_box = tk.Frame(analysis_header, bg=PANEL)
        player_box.pack(side="right")
        self.combo(player_box, "Я играю", self.player, (LIKE_BOTTOM, WHITE, BLACK),
                   8, self.request_analysis, bg=PANEL)
        best = tk.Frame(analysis, bg=PANEL)
        best.pack(fill="x")
        self.label(best, variable=self.title_move, size=34, bold=True, bg=PANEL).pack(side="left")
        self.squares_label = self.label(best, variable=self.move_squares, size=13, color=ACCENT, bg=PANEL)
        self.squares_label.pack(
            side="left", padx=(12, 0), anchor="s", pady=(0, 10)
        )
        self.label(analysis, variable=self.position, color=MUTED, bg=PANEL).pack(anchor="w")
        self.fast_arrow_check = tk.Checkbutton(
            analysis, text="Быстрые стрелки", variable=self.fast_arrows,
            command=self.toggle_fast_arrows, bg=PANEL, fg=TEXT,
            activebackground=PANEL, activeforeground=TEXT, selectcolor=BG,
            font=("Segoe UI", 10), cursor="hand2", highlightthickness=0,
        )
        self.fast_arrow_check.pack(anchor="w", pady=(6, 0))
        tk.Frame(analysis, bg="#3d3f46", height=1).pack(fill="x", pady=(10, 7))
        self.evaluation = self.label(analysis, bg=PANEL, bold=True)
        self.evaluation.pack(anchor="w")
        self.variation = self.label(analysis, bg=PANEL, color=MUTED, size=10, wraplength=280)
        self.variation.pack(anchor="w", pady=(5, 0))

        footer = tk.Frame(outer, bg=BG)
        footer.pack(side="bottom", fill="x", before=content)
        fenbar = tk.Frame(footer, bg=BG, pady=10)
        fenbar.pack(fill="x")
        self.label(fenbar, "FEN", size=10, bold=True, color=MUTED).pack(side="left", padx=(0, 8))
        entry = tk.Entry(fenbar, textvariable=self.fen, bg=PANEL, fg=TEXT,
                         insertbackground=TEXT, relief="flat", font=("Consolas", 11))
        entry.pack(side="left", fill="x", expand=True, ipady=6)
        entry.bind("<Return>", lambda event: self.load_fen())
        self.button(fenbar, "Применить FEN", self.load_fen).pack(side="right", padx=(8, 0))

    @staticmethod
    def label(parent, text="", variable=None, color=TEXT, bg=BG, size=11, bold=False, **kwargs):
        return tk.Label(parent, text=text, textvariable=variable, fg=color, bg=bg,
                        font=("Segoe UI", size, "bold" if bold else "normal"),
                        justify="left", **kwargs)

    @staticmethod
    def button(parent, text, command, primary=False):
        return tk.Button(parent, text=text, command=command, padx=11, pady=5,
                         bg=ACCENT if primary else "#353740", fg=BG if primary else TEXT,
                         activebackground="#f6c295" if primary else "#50525b",
                         activeforeground=BG if primary else TEXT, disabledforeground=MUTED,
                         font=("Segoe UI", 10, "bold"), cursor="hand2", relief="flat",
                         highlightthickness=0, borderwidth=0)

    def combo(self, parent, text, variable, values, width, callback, bg=BG):
        self.label(parent, text, size=10, color=MUTED, bg=bg).pack(side="left", padx=(0, 5))
        box = ttk.Combobox(parent, textvariable=variable, values=values,
                           state="readonly", width=width, font=("Segoe UI", 10))
        box.pack(side="left", padx=(0, 13))
        box.bind("<<ComboboxSelected>>", lambda event: callback())
        return box

    def set_board(self, board, new_game=False):
        self.position_ready = True
        self.bootstrap = None
        self.tracking_out_of_sync = False
        self.new_game_detected = new_game
        if new_game:
            self.autoplay_attempt = None
        self.board = board
        self.fen.set(board.fen())
        outcome = board.outcome()
        self.outcome_message = None
        if outcome is not None:
            if outcome.winner is None:
                self.outcome_message = "Партия завершилась вничью."
            else:
                winner = "белые" if outcome.winner else "чёрные"
                self.outcome_message = f"Мат. Выиграли {winner}."
        self.position.set(self.outcome_message or
                          f"Ходят {'белые' if board.turn else 'чёрные'} · ход {board.fullmove_number}")
        self.request_analysis()

    def clear_analysis(self):
        self.position_ready = False
        self.bootstrap = None
        self.outcome_message = None
        self.invalidate_search()
        self.queued = False
        self.lines = []
        self.provisional = False
        self.position.set("Ожидаю позицию")
        self.engine_status.set("Stockfish 19 · NNUE")
        self.render_lines()

    def is_opponent_turn(self):
        player = self.player.get()
        plays_white = self.white_bottom if player == LIKE_BOTTOM else player == WHITE
        return self.board.turn != plays_white

    def change_analysis_level(self):
        if not self.is_opponent_turn():
            self.request_analysis()

    def request_analysis(self):
        if not self.position_ready:
            return
        self.invalidate_search()
        self.lines = []
        self.provisional = False
        self.render_lines()
        self.queued = self.outcome_message is None
        if self.queued:
            self.engine_status.set("Stockfish 19 · прогноз соперника…" if self.is_opponent_turn()
                                   else "Stockfish 19 · анализирую…")
        else:
            self.engine_status.set("Stockfish 19 · позиция завершена")
            self.title_move.set(self.board.result())
        self.start_job()

    def invalidate_search(self):
        self.version += 1
        for opponent, (_, job, cancelled) in self.jobs.items():
            if not job.done() and not cancelled.is_set():
                cancelled.set()
                self.engines[opponent].stop()

    def warmup_engines(self):
        if self.engines_warming:
            return
        self.engines_warming = True
        for opponent, worker in self.workers.items():
            worker.submit(self.engines[opponent].start)

    def start_job(self):
        opponent = self.is_opponent_turn()
        if opponent not in self.jobs and self.queued:
            self.queued = False
            seconds = OPPONENT_SEARCH_SECONDS if opponent else LEVELS[self.mode.get()]
            version = self.version
            cancelled = Event()

            def publish(lines):
                self.search_updates.put((version, lines))

            job = self.workers[opponent].submit(self.engines[opponent].analyse, self.board.copy(),
                                                seconds, cancelled, None if opponent else publish)
            self.jobs[opponent] = version, job, cancelled

    def poll_engine(self):
        while True:
            try:
                version, lines = self.search_updates.get_nowait()
            except Empty:
                break
            if version == self.version:
                self.apply_engine_lines(lines, "Уточняю ход", provisional=True)
        for opponent, (version, job, _) in list(self.jobs.items()):
            if not job.done():
                continue
            del self.jobs[opponent]
            if version == self.version:
                try:
                    lines = [line for line in job.result() if line.get("pv") and "score" in line]
                except Exception as error:
                    self.engine_status.set("Stockfish · ошибка")
                    self.notice.set(f"Ошибка Stockfish: {error}")
                else:
                    status = "Быстрый прогноз" if opponent else "Stockfish 19"
                    self.apply_engine_lines(lines, status)
        self.start_job()
        self.root.after(ENGINE_POLL_MS, self.poll_engine)

    def apply_engine_lines(self, lines, status, provisional=False):
        self.lines = lines
        self.provisional = provisional
        hint = self.current_hint()
        if provisional and hint is None:
            self.engine_status.set("Stockfish 19 · анализирую…")
        else:
            depth = hint.get("depth", "—") if hint else "—"
            self.engine_status.set(f"{status} · глубина {depth}")
        self.render_lines()
        if self.autoplay.get() and hint:
            self.root.after(0, self.try_autoplay)

    def current_hint(self):
        if self.lines and (not self.provisional or self.fast_arrows.get()):
            return self.lines[0]
        return None

    def toggle_fast_arrows(self):
        if self.provisional:
            self.apply_engine_lines(self.lines, "Уточняю ход", provisional=True)

    def render_lines(self):
        self.refresh_overlay()
        opponent = self.position_ready and self.is_opponent_turn()
        line = self.current_hint()
        color = PREVIEW_ARROW if self.provisional and line else OWN_ARROW
        if opponent:
            color = FORECAST_ACCENT
        self.hint_title.configure(text="Ход соперника" if opponent else "Лучший ход", fg=color)
        self.squares_label.configure(fg=color)
        if line:
            move = line["pv"][0]
            score = line["score"].white()
            evaluation = f"Мат {score.mate():+}" if score.is_mate() else f"{score.score() / 100:+.2f}"
            self.evaluation.configure(text=f"Оценка {evaluation}", fg=color)
            self.variation.configure(text=self.board.variation_san(line["pv"][:5]))
            self.title_move.set(self.board.san(move))
            self.move_squares.set(f"{chess.square_name(move.from_square)} → {chess.square_name(move.to_square)}")
        else:
            move = None
            self.title_move.set("—")
            self.move_squares.set("")
            self.evaluation.configure(text="")
            self.variation.configure(text="")
        self.preview.display(self.board, self.white_bottom, None if opponent else move,
                             provisional=self.provisional)

    def choose_window(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("Источник партии")
        dialog.configure(bg=PANEL, padx=16, pady=14)
        dialog.geometry("560x370")
        dialog.minsize(390, 260)
        dialog.transient(self.root)
        self.label(dialog, "Выберите окно с партией", bg=PANEL, bold=True).pack(anchor="w", pady=(0, 10))
        controls = tk.Frame(dialog, bg=PANEL)
        controls.pack(side="bottom", fill="x", pady=(10, 0))
        body = tk.Frame(dialog, bg=PANEL)
        body.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(body)
        scroll.pack(side="right", fill="y")
        choices = tk.Listbox(
            body, bg=BG, fg=TEXT, selectbackground=ACCENT, selectforeground=BG,
            font=("Segoe UI", 11), exportselection=False, relief="flat",
            highlightthickness=0, yscrollcommand=scroll.set,
        )
        choices.pack(side="left", fill="both", expand=True)
        scroll.configure(command=choices.yview)
        sources = []

        def refresh():
            selected = choices.curselection()
            current = sources[selected[0]] if selected else self.window_source
            sources[:] = [None, *list_windows(self.root)]
            choices.delete(0, "end")
            choices.insert("end", "Весь экран", *(window.title for window in sources[1:]))
            index = next(
                (i for i, option in enumerate(sources) if option and current
                 and option.handle == current.handle and option.pid == current.pid),
                0,
            )
            choices.selection_set(index)
            choices.activate(index)
            choices.see(index)

        def apply(event=None):
            selected = choices.curselection()
            if not selected:
                return
            new_source = sources[selected[0]]
            dialog.destroy()
            self.set_window_source(new_source)

        self.button(controls, "Обновить список", refresh).pack(side="left")
        self.button(controls, "Выбрать", apply, primary=True).pack(side="right")
        choices.bind("<Double-Button-1>", apply)
        dialog.bind("<Return>", apply)
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        refresh()
        dialog.grab_set()
        choices.focus_set()

    def set_window_source(self, source):
        if self.window_source == source:
            return
        self.pause_autoplay()
        self.window_source = source
        self.orientation_known = False
        self.rect = None
        self.overlay_rect = None
        self.desktop_anchor = None
        self.hint_overlay.hide()
        self.source_frame_size = None
        self.pending_layout = None
        self.auto.set(False)
        self.clear_analysis()
        title = source.title if source else "весь экран"
        caption = title if len(title) <= 34 else f"{title[:33]}…"
        self.source_caption.set(caption if source else "Весь экран")
        self.notice.set("Источник изменён. Нажмите «Выделить доску».")

    @staticmethod
    def theme_path(name):
        return THEME_DIR / f"theme-{name}.npz"

    @staticmethod
    def theme_names():
        names = sorted((path.stem[6:] for path in THEME_DIR.glob("theme-*.npz")), key=str.casefold)
        return (DEFAULT_THEME, *names)

    def restore_theme(self):
        try:
            name = (THEME_DIR / "active.txt").read_text(encoding="utf-8")
            if name != DEFAULT_THEME and re.fullmatch(THEME_PATTERN, name):
                self.recognizer.load(self.theme_path(name))
                self.theme.set(name)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, BadZipFile):
            self.notice.set("Сохранённую тему открыть не удалось. Выбрана стандартная.")

    def remember_theme(self, name):
        THEME_DIR.mkdir(parents=True, exist_ok=True)
        current = THEME_DIR / "active.txt"
        temporary = current.with_suffix(".tmp")
        temporary.write_text(name, encoding="utf-8")
        temporary.replace(current)

    def change_theme(self):
        self.pause_autoplay()
        name = self.theme.get()
        try:
            if name == DEFAULT_THEME:
                self.recognizer.reset()
            else:
                self.recognizer.load(self.theme_path(name))
        except (OSError, ValueError, KeyError, BadZipFile):
            self.recognizer.reset()
            self.theme.set(DEFAULT_THEME)
            self.notice.set("Эта тема не открылась. Выбрана стандартная.")
        else:
            try:
                self.remember_theme(name)
            except OSError:
                self.notice.set("Тема выбрана для этого запуска.")
            else:
                self.notice.set("Тема выбрана. Нажмите «Выделить доску» или «Считать заново».")
        self.auto.set(False)
        self.pending_layout = None
        self.bootstrap = None

    def teach_theme(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("Обучить тему фигур")
        dialog.configure(bg=PANEL, padx=19, pady=16)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        name = tk.StringVar(value=self.theme.get() if self.theme.get() != DEFAULT_THEME else "Моя тема")
        moves = tk.StringVar()
        error_message = tk.StringVar()
        self.label(dialog, "Сохранить внешний вид фигур", bg=PANEL, bold=True, size=14).pack(anchor="w")
        explanation = (
            "Откройте начальную расстановку в окне партии. Для новой темы укажите цвет фигур "
            "снизу в главном окне. Если уже сделали ходы, введите их ниже."
        )
        self.label(dialog, explanation, bg=PANEL, color=MUTED, wraplength=440).pack(anchor="w", pady=(5, 12))
        for title, value in (
            ("Название темы", name), ("Ходы с начала или FEN · пример 1. d4 d5", moves)
        ):
            self.label(dialog, title, bg=PANEL, size=10, bold=True).pack(anchor="w")
            entry = tk.Entry(dialog, textvariable=value, width=48, bg=BG, fg=TEXT, insertbackground=TEXT,
                             relief="flat", font=("Segoe UI", 11))
            entry.pack(fill="x", ipady=5, pady=(4, 10))
        self.label(dialog, variable=error_message, bg=PANEL, color=ACCENT,
                   size=10, wraplength=440).pack(anchor="w")

        def begin(event=None):
            value = name.get().strip()
            if not re.fullmatch(THEME_PATTERN, value):
                error_message.set("Используйте до 32 букв, цифр, пробелов или дефисов.")
                return
            try:
                reference = training_position(moves.get().strip())
            except ValueError:
                error_message.set("Проверьте ходы. Пример: 1. d4 d5 2. c4. Для начала оставьте поле пустым.")
                return
            value = next((theme for theme in self.theme_names() if theme.casefold() == value.casefold()), value)
            dialog.destroy()
            self.start_capture((value, reference))

        self.button(dialog, "Выделить доску для обучения", begin, primary=True).pack(side="right")
        dialog.bind("<Return>", begin)
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        dialog.grab_set()

    def source_changed(self):
        self.pause_autoplay()
        self.auto.set(False)
        self.pending_layout = None
        self.bootstrap = None
        self.overlay_rect = None
        self.notice.set("Нажмите «Считать заново», чтобы применить очередь хода к снимку.")

    def orientation_changed(self):
        self.source_changed()
        if self.bottom.get() != AUTO_BOTTOM:
            self.white_bottom = self.bottom.get() == WHITE
            self.orientation_known = True
        self.render_lines()
        if self.player.get() == LIKE_BOTTOM:
            self.request_analysis()
        self.notice.set("Ориентация изменена. Считайте доску заново перед отслеживанием.")

    def toggle_auto(self):
        self.pending_layout = None
        self.unclear_frames = 0
        self.follow_requested = self.auto.get()
        if self.auto.get() and (self.rect is None or (not self.position_ready and self.bootstrap is None)):
            self.auto.set(False)
            self.notice.set("Сначала выделите доску и дождитесь распознавания позиции.")
        elif self.auto.get():
            self.notice.set(
                "Отслеживание включено. Оставьте окно партии развёрнутым."
                if self.window_source else
                "Отслеживание включено. Оставьте всю доску видимой."
            )
        else:
            self.pause_autoplay()
            self.notice.set("Отслеживание приостановлено.")

    def poll_hotkey(self):
        try:
            action, event = self.hotkey.events.get_nowait()
        except Empty:
            pass
        else:
            if event == "ready":
                if action == "board":
                    self.capture_button.configure(text=f"Выделить доску · {BOARD_SHORTCUT}")
                else:
                    self.autoplay_check.configure(text=f"Автоигра · {AUTOPLAY_SHORTCUT}")
            elif event == "unavailable":
                shortcut = BOARD_SHORTCUT if action == "board" else AUTOPLAY_SHORTCUT
                self.notice.set(f"Сочетание {shortcut} занято. Используйте кнопку в ChessScope.")
            elif action == "autoplay":
                self.autoplay.set(not self.autoplay.get())
                self.toggle_autoplay()
            elif not self.capturing and self.root.grab_current() is None:
                self.start_capture(return_focus=foreground_window())
        self.root.after(55, self.poll_hotkey)

    def start_capture(self, training=None, return_focus=None):
        if self.capturing:
            return
        self.pause_autoplay()
        self.warmup_engines()
        self.capturing = True
        self.hint_overlay.hide()
        source = self.window_source
        if source is None and self.root.state() in ("normal", "zoomed"):
            self.root.withdraw()

        def complete(rect, image, size=None):
            self.finish_capture(rect, image, training, size)
            if return_focus:
                self.root.after_idle(lambda: restore_foreground(return_focus))

        def select():
            try:
                ScreenSelection(
                    self.root, complete,
                    calibrate=training is not None, source=source,
                )
            except WindowCaptureError as error:
                complete(None, None)
                self.notice.set(str(error))
            except (OSError, tk.TclError) as error:
                complete(None, None)
                self.notice.set(f"Ошибка захвата экрана: {error}")

        if training:
            self.notice.set("Выделите всю доску с той позицией, которую указали для обучения.")
        self.root.after(220 if source is None else 0, select)

    def finish_capture(self, rect, image, training=None, size=None):
        self.capturing = False
        if rect is not None and self.window_source is None:
            x1, y1, x2, y2 = rect
            handle = window_at((x1 + x2) // 2, (y1 + y2) // 2)
            frame = client_frame(handle)
            self.desktop_anchor = (WindowSource(handle, window_pid(handle), ""), frame) if frame else None
        if self.root.state() == "withdrawn":
            self.root.deiconify()
        if rect is None:
            return
        self.rect = rect
        self.overlay_rect = rect
        self.source_frame_size = size
        self.auto.set(False)
        self.pending_layout = None
        if training:
            name, reference = training
            try:
                white = self.training_orientation(image, reference)
                self.recognizer.calibrate(image, white, reference)
            except ValueError as error:
                self.clear_analysis()
                self.notice.set(str(error))
                return
            self.white_bottom = white
            self.orientation_known = True
            self.theme.set(name)
            self.set_board(reference)
            self.auto.set(self.follow_requested)
            try:
                THEME_DIR.mkdir(parents=True, exist_ok=True)
                self.recognizer.save(self.theme_path(name))
                self.remember_theme(name)
            except OSError:
                self.notice.set("Тема обучена для этого запуска. Сохранить её на диск не удалось.")
            else:
                self.theme_box.configure(values=self.theme_names())
                tracking = "Отслеживание включено." if self.auto.get() else "Отслеживание на паузе."
                self.notice.set(f"Тема «{name}» сохранена. {tracking}")
        else:
            self.read_again(image)

    def training_orientation(self, image, reference):
        if self.bottom.get() != AUTO_BOTTOM:
            return self.bottom.get() == WHITE
        try:
            raw = self.recognizer.read(image, True)
        except ValueError:
            raw = ""
        expected = reference.board_fen()
        options = [white for white in (True, False) if oriented_layout(raw, white) == expected]
        if len(options) == 1:
            return options[0]
        raise ValueError("Для обучения этой темы выберите «Белые» или «Чёрные» в поле «Цвет снизу».")

    def capture_board(self):
        if self.window_source is None:
            if self.hint_overlay.shown is not None and not self.hint_overlay.capture_excluded:
                anchored = self.capture_desktop_window()
                if anchored is not None:
                    return anchored
                # The desktop snapshot includes topmost Tk windows on some displays.
                self.hint_overlay.hide()
                wait_for_window_composition()
            image, self.overlay_rect = grab_board(self.rect)
            return image
        image = grab_window(self.window_source)
        if image.size != self.source_frame_size:
            raise WindowCaptureError("Размер окна партии изменился. Выделите доску заново.")
        self.overlay_rect = align_board(image, self.rect)
        return image.crop(self.overlay_rect)

    def capture_desktop_window(self):
        if self.desktop_anchor is None:
            return None
        source, frame = self.desktop_anchor
        (x, y), (width, height) = frame
        left, top, right, bottom = self.rect
        local = (left - x, top - y, right - x, bottom - y)
        if not (0 <= local[0] < local[2] <= width and 0 <= local[1] < local[3] <= height):
            return None
        try:
            image = grab_window(source)
        except WindowCaptureError:
            return None
        if image.size != (width, height) or client_frame(source.handle) != frame:
            return None
        a, b, c, d = align_board(image, local)
        self.overlay_rect = x + a, y + b, x + c, y + d
        return image.crop((a, b, c, d))

    def overlay_placement(self):
        if self.overlay_rect is None:
            return None
        if self.window_source is None:
            if self.desktop_anchor is None:
                return None
            source, original = self.desktop_anchor
            if client_frame(source.handle) != original:
                return None
            return source.handle, self.overlay_rect
        handle = self.window_source.handle
        frame = client_frame(handle)
        if frame is None or frame[1] != self.source_frame_size:
            return None
        (x, y), _ = frame
        left, top, right, bottom = self.overlay_rect
        return handle, (x + left, y + top, x + right, y + bottom)

    def update_overlay(self):
        self.refresh_overlay()
        self.try_autoplay()
        self.root.after(OVERLAY_POLL_MS, self.update_overlay)

    def set_autoplay_note(self, message):
        if self.autoplay_note.get() == message:
            return
        self.autoplay_note.set(message)
        if message:
            self.autoplay_note_label.pack(anchor="w")
        else:
            self.autoplay_note_label.pack_forget()

    def pause_autoplay(self, message=""):
        self.mouse_drag.cancel()
        self.autoplay.set(False)
        self.autoplay_attempt = None
        self.set_autoplay_note(message)

    def toggle_autoplay(self):
        if not self.autoplay.get():
            self.pause_autoplay()
            return
        if self.rect is None or self.capturing or not (self.position_ready or self.bootstrap):
            self.pause_autoplay("Сначала выделите доску и дождитесь распознавания.")
            return
        self.autoplay_attempt = None
        self.set_autoplay_note("Автоигра включена. Откройте окно партии.")
        self.auto.set(True)
        self.follow_requested = True

    def try_autoplay(self):
        if not self.autoplay.get() or self.mouse_drag.active:
            return
        fen = self.board.fen()
        if self.autoplay_attempt is not None and self.autoplay_attempt[0] == fen:
            if monotonic() - self.autoplay_attempt[1] >= 3:
                self.pause_autoplay("Ход не подтвердился. Автоигра на паузе.")
            return
        line = self.current_hint()
        if (not self.position_ready or not self.auto.get() or not line
                or self.is_opponent_turn() or self.capturing or self.pending_layout is not None
                or self.tracking_out_of_sync or self.unclear_frames or self.root.grab_current() is not None):
            return
        placement = self.overlay_placement()
        if placement is None:
            self.set_autoplay_note("Автоигра ждёт видимую доску. При необходимости выделите её заново.")
            return
        if foreground_window() != placement[0]:
            self.set_autoplay_note("Автоигра ждёт, пока окно партии станет активным.")
            return
        if input_busy():
            return
        move = line["pv"][0]
        if move not in self.board.legal_moves:
            return
        try:
            raw = self.read_tracked_frame(self.capture_board())
        except (OSError, ValueError):
            self.set_autoplay_note("Автоигра ждёт, пока доска снова распознается.")
            return
        if oriented_layout(raw, self.white_bottom) != self.board.board_fen():
            return
        latest = self.overlay_placement()
        if latest is None or latest[0] != placement[0]:
            return
        handle, rect = latest
        start = square_center(rect, move.from_square, self.white_bottom)
        end = square_center(rect, move.to_square, self.white_bottom)
        if window_at(*start) != handle or window_at(*end) != handle:
            self.set_autoplay_note("Автоигра ждёт, пока обе клетки хода будут видны.")
            return
        if self.mouse_drag.start(handle, start, end, lambda success: self.finish_autoplay_move(move, success)):
            self.autoplay_attempt = fen, monotonic()
            self.set_autoplay_note("")
        elif not input_busy():
            self.set_autoplay_note("Автоигра не смогла начать перетаскивание в окне партии.")

    def finish_autoplay_move(self, move, success):
        if not success:
            self.pause_autoplay("Перетаскивание прервано. Автоигра на паузе.")
        elif move.promotion:
            piece = {chess.QUEEN: "ферзя", chess.ROOK: "ладью",
                     chess.BISHOP: "слона", chess.KNIGHT: "коня"}[move.promotion]
            self.pause_autoplay(f"Для превращения Stockfish предлагает {piece}. Автоигра на паузе.")

    def refresh_overlay(self):
        line = self.current_hint()
        if (self.on_board.get() and line and not self.capturing
                and not self.is_opponent_turn() and not self.tracking_out_of_sync
                and not self.capture_is_unclear()):
            placement = self.overlay_placement()
        else:
            placement = None
        if placement and board_is_visible(*placement):
            move = line["pv"][0]
            rect = placement[1]
            previous = self.hint_overlay.shown
            if previous and all(abs(a - b) <= 1 for a, b in zip(previous[0], rect)):
                rect = previous[0]
            self.hint_overlay.show(rect, move, self.white_bottom, self.provisional)
        else:
            self.hint_overlay.hide()

    def read_again(self, image=None):
        if self.rect is None:
            self.start_capture()
            return
        try:
            if image is None:
                image = self.capture_board()
            layout = self.read_capture_layout(image)
            white, board = self.resolve_capture(image, layout)
        except AmbiguousCapture as error:
            self.wait_for_turn(layout, error.candidates)
            return
        except WindowCaptureError as error:
            self.auto.set(False)
            self.notice.set(str(error))
            return
        except (ValueError, OSError) as error:
            self.auto.set(False)
            self.clear_analysis()
            self.notice.set(f"{error} Для нового оформления нажмите «Обучить тему».")
            return
        self.accept_capture(white, board)

    def read_capture_layout(self, image):
        try:
            return self.recognizer.read(image, True)
        except ValueError as original:
            matches = []
            for name in self.theme_names():
                if name == self.theme.get():
                    continue
                recognizer = Recognizer()
                try:
                    if name != DEFAULT_THEME:
                        recognizer.load(self.theme_path(name))
                    layout = recognizer.read(image, True)
                    self.resolve_capture(image, layout)
                except AmbiguousCapture:
                    pass
                except (ValueError, OSError, KeyError, BadZipFile):
                    continue
                matches.append((name, recognizer, layout))
            if matches and len({layout for _, _, layout in matches}) == 1:
                name, self.recognizer, layout = matches[0]
                self.theme.set(name)
                return layout
            raise original from None

    def resolve_capture(self, image, layout):
        orientations = (True, False) if self.bottom.get() == AUTO_BOTTOM else (self.bottom.get() == WHITE,)
        turn = None if self.side.get() == AUTO_BOTTOM else self.side.get() == WHITE
        previous = self.board if self.position_ready and (turn is None or turn == self.board.turn) else None
        preferred = self.white_bottom if self.orientation_known else None
        return capture_position(layout, turn, orientations, previous, preferred, highlighted_move(image, layout))

    def accept_capture(self, white, board):
        self.pending_layout = None
        self.unclear_frames = 0
        self.white_bottom = white
        self.orientation_known = True
        self.set_board(board)
        self.auto.set(self.follow_requested)
        side = "Белые" if white else "Чёрные"
        tracking = "Отслеживание включено." if self.auto.get() else "Включите «Следить за ходами»."
        self.notice.set(f"Позиция считана. {side} снизу. {tracking}")

    def wait_for_turn(self, layout, candidates):
        self.clear_analysis()
        self.fen.set("")
        self.pending_layout = None
        self.bootstrap = layout, candidates
        self.auto.set(self.follow_requested)
        if len({white for white, _ in candidates}) == 1:
            white, board = candidates[0]
            self.preview.display(board, white)
        if self.auto.get():
            self.notice.set("Фигуры распознаны. Следующий ход поможет уточнить позицию. Можно указать очередь вручную.")
        else:
            self.notice.set("Фигуры распознаны. Включите «Следить за ходами» или укажите, чей ход.")

    def update_bootstrap(self, image, layout):
        before, candidates = self.bootstrap
        if layout == before:
            self.pending_layout = None
            return
        if layout != self.pending_layout:
            self.pending_layout = layout
            return
        matches = continue_capture(candidates, layout)
        if len(matches) == 1:
            self.accept_capture(*matches[0])
            return
        try:
            result = self.resolve_capture(image, layout)
        except AmbiguousCapture as error:
            self.wait_for_turn(layout, matches or error.candidates)
        except ValueError as error:
            self.notice.set(str(error))
        else:
            self.accept_capture(*result)

    def capture_is_unclear(self):
        return self.unclear_frames >= 3 and monotonic() - self.unclear_started >= UNCLEAR_SECONDS

    def track(self):
        started = monotonic()
        if self.rect and self.auto.get() and not self.capturing and not self.mouse_drag.active:
            try:
                image = self.capture_board()
                white = self.white_bottom if self.bootstrap is None else True
                layout = oriented_layout(self.read_tracked_frame(image), white)
            except WindowCaptureError as error:
                self.pending_layout = None
                self.unclear_frames = 0
                self.notice.set(str(error))
            except ValueError as error:
                self.pending_layout = None
                if not self.unclear_frames:
                    self.unclear_started = monotonic()
                self.unclear_frames += 1
                if self.capture_is_unclear():
                    self.notice.set(f"{error} Показана последняя считанная позиция. Проверьте тему и границы доски.")
            except OSError:
                self.pending_layout = None
                self.notice.set("Не удалось получить снимок доски.")
            else:
                self.unclear_frames = 0
                if self.bootstrap is None:
                    self.update_tracked_layout(layout)
                else:
                    self.update_bootstrap(image, layout)
        confirming = self.pending_layout is not None and not self.tracking_out_of_sync
        interval = CONFIRM_INTERVAL_MS if confirming else TRACK_INTERVAL_MS
        spent = round((monotonic() - started) * 1000)
        self.root.after(max(25, interval - spent), self.track)

    def read_tracked_frame(self, image):
        pixels = image.tobytes()
        model = self.recognizer.alpha
        if self.frame_cache is not None:
            previous_model, size, previous_pixels, layout = self.frame_cache
            if previous_model is model and size == image.size and previous_pixels == pixels:
                return layout
        layout = self.recognizer.read(image, True)
        self.frame_cache = model, image.size, pixels, layout
        return layout

    def update_tracked_layout(self, layout):
        if layout == self.board.board_fen():
            self.pending_layout = None
            self.tracking_out_of_sync = False
            if self.outcome_message:
                self.notice.set(f"{self.outcome_message} Ожидаю новую партию.")
            elif self.new_game_detected:
                self.notice.set("Новая партия распознана. Отслеживание включено.")
            elif self.board.move_stack:
                last = self.board.peek()
                squares = f"{chess.square_name(last.from_square)} → {chess.square_name(last.to_square)}"
                self.notice.set(f"Последний ход {squares}. Отслеживание включено.")
            else:
                side = "Белые" if self.white_bottom else "Чёрные"
                self.notice.set(f"{side} снизу. Отслеживание включено. Ожидаю ход.")
            return
        if layout != self.pending_layout:
            self.pending_layout = layout
            return
        candidate, new_game = follow_position(self.board, layout)
        if candidate is None and self.bottom.get() == AUTO_BOTTOM:
            candidate, new_game = follow_position(self.board, oriented_layout(layout, False))
            if candidate is not None:
                self.white_bottom = not self.white_bottom
                self.orientation_known = True
        if candidate is None:
            self.tracking_out_of_sync = True
            self.notice.set("Не удалось восстановить ходы. Проверьте «Цвет снизу» и нажмите «Считать заново».")
            return
        self.pending_layout = None
        self.set_board(candidate, new_game=new_game)
        if self.outcome_message:
            self.notice.set(f"{self.outcome_message} Ожидаю новую партию.")
        elif new_game:
            self.notice.set("Новая партия распознана. Отслеживание включено.")
        else:
            self.notice.set("Ход распознан. Отслеживание включено.")

    def load_fen(self):
        try:
            board = chess.Board(self.fen.get().strip())
            if not board.is_valid():
                raise ValueError
        except ValueError:
            self.notice.set("Проверьте FEN: эта позиция не проходит проверку правил.")
            return
        self.pending_layout = None
        self.overlay_rect = None
        self.pause_autoplay()
        self.auto.set(False)
        self.set_board(board)
        self.notice.set("Позиция из FEN загружена.")

    def open_demo(self):
        if self.demo is None or not self.demo.winfo_exists():
            self.demo = Demo(self.root)
        self.demo.deiconify()
        self.demo.lift()

    def close(self):
        self.mouse_drag.cancel()
        self.hotkey.close()
        self.invalidate_search()
        for opponent, worker in self.workers.items():
            worker.submit(self.engines[opponent].close)
            worker.shutdown(wait=False)
        self.root.destroy()


class Demo(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.title("Учебная доска — ChessScope")
        self.configure(bg=BG)
        self.geometry("416x461")
        self.resizable(False, False)
        self.board = chess.Board()
        self.selected = None
        self.white_bottom = True
        bar = tk.Frame(self, bg=BG, pady=4)
        bar.pack(fill="x")
        ChessScope.button(bar, "Сначала", self.reset).pack(side="left", padx=5)
        ChessScope.button(bar, "Перевернуть", self.flip).pack(side="right", padx=5)
        self.view = BoardView(self, width=416, height=416)
        self.view.pack()
        self.view.bind("<Button-1>", self.click)
        self.view.bind("<ButtonRelease-1>", self.release)
        self.pressed_square = None

    def reset(self):
        self.board.reset()
        self.selected = None
        self.view.display(self.board, self.white_bottom)

    def flip(self):
        self.white_bottom = not self.white_bottom
        self.view.display(self.board, self.white_bottom, selected=self.selected)

    def click(self, event):
        square = self.view.square_at(event.x, event.y)
        self.pressed_square = square
        if square is None:
            return
        if self.selected is not None:
            move = chess.Move(self.selected, square)
            piece = self.board.piece_at(self.selected)
            if piece.piece_type == chess.PAWN and chess.square_rank(square) in (0, 7):
                move.promotion = chess.QUEEN
            if move in self.board.legal_moves:
                self.board.push(move)
                self.selected = None
                self.view.display(self.board, self.white_bottom)
                return
        piece = self.board.piece_at(square)
        self.selected = square if piece and piece.color == self.board.turn else None
        self.view.display(self.board, self.white_bottom, selected=self.selected)

    def release(self, event):
        target = self.view.square_at(event.x, event.y)
        if self.selected is not None and self.pressed_square == self.selected and target != self.selected:
            self.click(event)
        self.pressed_square = None


if __name__ == "__main__":
    enable_screen_coordinates()
    main = tk.Tk()
    ChessScope(main)
    main.mainloop()
