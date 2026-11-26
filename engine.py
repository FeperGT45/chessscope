import os
from pathlib import Path
import subprocess
from threading import Lock

import chess
import chess.engine


class Stockfish:
    def __init__(self, threads=None, hash_mb=128, lines=3):
        self.process = None
        self.threads = threads if threads is not None else min(8, max(1, (os.cpu_count() or 2) - 1))
        self.hash_mb = hash_mb
        self.lines = lines
        self.analysis_lock = Lock()
        self.active_analysis = None

    def start(self):
        if self.process is None:
            path = Path(__file__).resolve().parent / "engine" / "stockfish"
            executable = next(path.glob("stockfish-windows-*.exe"), None)
            if executable is None:
                raise FileNotFoundError("Stockfish не найден. Запустите Start.cmd для установки.")
            process = chess.engine.SimpleEngine.popen_uci(
                str(executable), creationflags=subprocess.CREATE_NO_WINDOW, timeout=8
            )
            try:
                process.configure({"Threads": self.threads, "Hash": self.hash_mb})
            except Exception:
                process.close()
                raise
            self.process = process

    def analyse(self, board, seconds, cancelled=None, preview=None):
        if cancelled is not None and cancelled.is_set():
            return []
        self.start()
        if cancelled is not None and cancelled.is_set():
            return []
        try:
            with self.process.analysis(board, chess.engine.Limit(time=seconds), multipv=self.lines) as analysis:
                with self.analysis_lock:
                    self.active_analysis = analysis
                try:
                    if cancelled is not None and cancelled.is_set():
                        return []
                    if preview is not None:
                        self.publish_preview(analysis, min(self.lines, board.legal_moves.count()), preview)
                    analysis.wait()
                    if cancelled is not None and cancelled.is_set():
                        return []
                    return analysis.multipv
                finally:
                    with self.analysis_lock:
                        self.active_analysis = None
        except (chess.engine.EngineTerminatedError, TimeoutError):
            self.close()
            raise

    @staticmethod
    def publish_preview(analysis, count, publish):
        depth = None
        lines = {}
        for info in analysis:
            if not (info.get("pv") and "score" in info and not {"lowerbound", "upperbound"} & info.keys()):
                continue
            level = info.get("depth", 0)
            if level != depth:
                lines.clear()
                depth = level
            lines[info.get("multipv", 1)] = info
            seconds = info.get("time", 0)
            ready = depth >= 14 or (depth >= 10 and seconds >= 0.09) or (depth >= 6 and seconds >= 0.18)
            if ready and all(index in lines for index in range(1, count + 1)):
                publish([lines[index] for index in range(1, count + 1)])
                return

    def stop(self):
        with self.analysis_lock:
            if self.active_analysis is not None:
                try:
                    self.active_analysis.stop()
                except chess.engine.EngineTerminatedError:
                    pass

    def close(self):
        if self.process is not None:
            self.process.close()
            self.process = None
