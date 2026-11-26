from pathlib import Path

import chess
import numpy as np
from PIL import Image

ASSETS = Path(__file__).resolve().parent / "assets" / "cburnett"
SIZE = 36
MARGIN = 3
SYMBOLS = "PNBRQKpnbrqk"
MIN_ASPECT, MAX_ASPECT = 0.72, 1.39


def sprite(symbol):
    name = ("w" if symbol.isupper() else "b") + symbol.upper()
    return Image.open(ASSETS / (name + ".png")).convert("RGBA")


def screen_order(white_bottom):
    order = [chess.square(file, rank)
             for rank in range(7, -1, -1) for file in range(8)]
    return order if white_bottom else order[::-1]


def align_board(image, rect):
    """Find the seven interior grid lines near each axis of the selection."""
    x1, y1, x2, y2 = rect
    if min(x2 - x1, y2 - y1) < 160:
        return rect
    padding = max(4, round(max(x2 - x1, y2 - y1) / 42))
    left, top = max(0, x1 - padding), max(0, y1 - padding)
    bounds = (left, top, min(image.width, x2 + padding), min(image.height, y2 + padding))
    rgb = np.asarray(image.crop(bounds).convert("RGB"), dtype=np.int16)
    horizontal = axis_grid(rgb, x1 - left, x2 - left, y1 - top, y2 - top)
    vertical = axis_grid(rgb.swapaxes(0, 1), y1 - top, y2 - top, x1 - left, x2 - left)
    if horizontal is None or vertical is None:
        return rect
    x1, x2 = (point + left for point in horizontal)
    y1, y2 = (point + top for point in vertical)
    border = max(x2 - x1, y2 - y1) / 96
    if -border <= x1 < x2 <= image.width + border and -border <= y1 < y2 <= image.height + border:
        if MIN_ASPECT <= (x2 - x1) / (y2 - y1) <= MAX_ASPECT:
            return x1, y1, x2, y2
    return rect


def checker_score(rgb, rect):
    left, top, right, bottom = rect
    dx, dy = (right - left) / 8, (bottom - top) / 8
    if not (min(dx, dy) >= 20 and MIN_ASPECT <= dx / dy <= MAX_ASPECT):
        return -np.inf
    rows, cols = np.indices((8, 8))
    xs = np.rint(left + (cols[..., None] + (0.13, 0.86, 0.13, 0.86)) * dx).astype(int)
    ys = np.rint(top + (rows[..., None] + (0.27, 0.27, 0.70, 0.70)) * dy).astype(int)
    if xs.min() < 0 or ys.min() < 0 or xs.max() >= rgb.shape[1] or ys.max() >= rgb.shape[0]:
        return -np.inf
    samples = np.median(rgb[ys, xs], axis=2)
    groups = [samples[(rows + cols) % 2 == parity] for parity in (0, 1)]
    models = [np.median(group, axis=0) for group in groups]
    separation = np.max(np.abs(models[0] - models[1]))
    if separation < 18:
        return -np.inf
    deviations = np.concatenate([
        np.max(np.abs(group - model), axis=1) for group, model in zip(groups, models)
    ])
    spread = np.percentile(deviations, 80)
    if spread > separation * 0.48:
        return -np.inf
    return separation / (15 + spread)


def axis_candidates(rgb):
    every = max(1, rgb.shape[0] // 340)
    contrast = np.max(np.abs(np.diff(rgb[::every], axis=1)), axis=2)
    signal = np.mean(contrast >= 20, axis=0)
    if signal.size < 159:
        return []
    positions = np.arange(2, signal.size - 2)
    neighbors = np.maximum.reduce([signal[positions + shift] for shift in (-2, -1, 1, 2)])
    peaks = positions[(signal[positions] >= 0.12) & (signal[positions] >= neighbors)]
    peaks = np.sort(peaks[np.argsort(signal[peaks])[-64:]])
    if peaks.size < 5:
        return []
    start, end = np.meshgrid(peaks + 1, peaks + 1)
    hypotheses = []
    for first, last in ((1, 7), (1, 6), (2, 7)):
        pitch = (end - start) / (last - first)
        origin = start - first * pitch
        finish = origin + 8 * pitch
        valid = (pitch >= 20) & (origin >= -pitch * 0.16) & (finish <= rgb.shape[1] + pitch * 0.16)
        pitch, origin = pitch[valid], origin[valid]
        if not pitch.size:
            continue
        interior = np.rint(origin[:, None] + pitch[:, None] * np.arange(1, 8)).astype(int) - 1
        measured = np.stack([signal[np.clip(interior + delta, 0, signal.size - 1)]
                             for delta in range(-3, 4)])
        strength = measured.max(axis=0)
        enough = (strength >= 0.12).sum(axis=1) >= 5
        for row in np.flatnonzero(enough):
            present = strength[row] >= 0.12
            marks = 1 + interior[row, present] + (measured[:, row, present].argmax(axis=0) - 3)
            indices = np.arange(1, 8)[present]
            step, offset = np.polyfit(indices, marks, 1)
            if np.max(np.abs(marks - (offset + step * indices))) <= max(2.2, step * 0.025):
                hypotheses.append((strength[row, present].sum(), round(offset), round(offset + step * 8)))
    result = []
    for score, a, b in sorted(hypotheses, reverse=True):
        if a < -(b - a) / 80 or b > rgb.shape[1] + (b - a) / 80:
            continue
        if any(abs(a - start) <= 3 and abs(b - end) <= 3 for start, end in result):
            continue
        result.append((a, b))
        if len(result) == 10:
            break
    return result


def locate_board(image, rect):
    """Find a checkerboard inside a loose selection, using independent cell pitches."""
    aligned = align_board(image, rect)
    x1, y1, x2, y2 = rect
    padding = max(3, min(20, round(min(x2 - x1, y2 - y1) / 42)))
    left, top = max(0, x1 - padding), max(0, y1 - padding)
    rgb = np.asarray(image.crop((left, top, min(image.width, x2 + padding),
                                 min(image.height, y2 + padding))).convert("RGB"), dtype=np.int16)
    local = (aligned[0] - left, aligned[1] - top, aligned[2] - left, aligned[3] - top)
    if aligned != rect and checker_score(rgb, local) > 1.1:
        return aligned
    horizontal = axis_candidates(rgb)
    vertical = axis_candidates(rgb.swapaxes(0, 1))
    boxes = ((a, b, c, d) for a, c in horizontal for b, d in vertical)
    best = max(boxes, key=lambda box: checker_score(rgb, box), default=None)
    if best is not None and checker_score(rgb, best) > 0.8:
        a, b, c, d = best
        return left + a, top + b, left + c, top + d
    if MIN_ASPECT <= (x2 - x1) / (y2 - y1) <= MAX_ASPECT:
        return aligned
    raise ValueError("Сетка 8×8 не найдена. Выделите область, в которую входят все клетки доски.")


def axis_grid(rgb, start, end, cross_start, cross_end):
    step = (end - start) / 8
    cross = (cross_end - cross_start) // 8
    # Skip the outer ranks and use the median so piece edges and text
    # do not dominate a line shared by many squares.
    strip = rgb[cross_start + cross:cross_end - cross:max(1, cross // 20)]
    if not strip.size:
        return None
    contrast = np.max(np.abs(np.diff(strip, axis=1)), axis=2)
    signal = np.median(contrast, axis=0)
    radius = max(3, round(step * 0.19))
    indices, peaks = [], []
    for index in range(1, 8):
        center = round(start + step * index) - 1
        low, high = max(0, center - radius), min(signal.size, center + radius + 1)
        if low >= high:
            continue
        band = signal[low:high]
        peak = int(np.argmax(band))
        if band[peak] >= 15 and band[peak] >= np.median(band) + 10:
            indices.append(index)
            peaks.append(low + peak + 1)
    if len(peaks) < 5:
        return None
    pitch, origin = np.polyfit(indices, peaks, 1)
    if max(abs(peak - (origin + pitch * index)) for index, peak in zip(indices, peaks)) > max(1.4, step * 0.025):
        return None
    finish = origin + pitch * 8
    if abs(origin - start) > radius or abs(finish - end) > radius:
        return None
    return round(origin), round(finish)


def cells(image, dtype=np.float32):
    width, height = image.size
    if min(width, height) < 160 or not MIN_ASPECT <= width / height <= MAX_ASPECT:
        raise ValueError("Не найдена сетка 8×8. Выделите область вокруг всей доски.")
    rgb = image.convert("RGB")
    for rank in range(8):
        for file in range(8):
            bounds = (
                round(file * width / 8), round(rank * height / 8),
                round((file + 1) * width / 8), round((rank + 1) * height / 8),
            )
            yield np.asarray(
                rgb.crop(bounds).resize((SIZE, SIZE), Image.Resampling.LANCZOS),
                dtype=dtype,
            )


def background(cell):
    # Sample both edges, omitting the corners with file/rank labels.
    return np.median(
        np.concatenate((cell[7:-7, 1:5], cell[7:-7, -5:-1]), axis=1),
        axis=(0, 1),
    )


def distance_from_background(cell, bg):
    return np.max(np.abs(cell - bg), axis=-1, keepdims=True)


def inset(array):
    return array[..., MARGIN:-MARGIN, MARGIN:-MARGIN, :]


class Recognizer:
    def __init__(self):
        self.templates = []
        for symbol in SYMBOLS:
            source = sprite(symbol)
            for width in (29, 32, 34, 36):
                resized = source.resize((width, width), Image.Resampling.LANCZOS)
                layer = Image.new("RGBA", (SIZE, SIZE))
                layer.paste(resized, ((SIZE - width) // 2,) * 2)
                rgba = np.asarray(layer, dtype=np.float32)
                self.templates.append((symbol, rgba[..., :3], rgba[..., 3:] / 255))
        self.reset()

    def reset(self):
        self.learned = False
        self._load(self.templates)

    def _load(self, templates):
        self.tile_cache = []
        blank = np.zeros((SIZE, SIZE, 3), dtype=np.float32)
        entries = [(".", blank, blank[..., :1]), *templates]
        self.symbols, rgb, alpha = zip(*entries)
        self.alpha = inset(np.stack(alpha))
        self.foreground = inset(np.stack(rgb)) * self.alpha

    def calibrate(self, image, white_bottom, reference=None):
        if reference is None:
            reference = chess.Board()
        missing = set(SYMBOLS) - {piece.symbol() for piece in reference.piece_map().values()}
        if missing:
            raise ValueError("Для обучения нужны все 12 видов фигур. Используйте более раннюю позицию.")
        observations = []
        empty_noise = []
        for square, cell in zip(screen_order(white_bottom), cells(image)):
            bg = background(cell)
            distance = distance_from_background(cell, bg)
            piece = reference.piece_at(square)
            observations.append((piece, cell, distance))
            if piece is None:
                empty_noise.append(np.percentile(inset(distance), 90))
        # Estimate the texture from many empty squares so that a last-move
        # highlight or a coordinate label cannot set the threshold alone.
        noise = max(7, min(26, float(np.percentile(empty_noise, 80))))
        samples = []
        for piece, cell, distance in observations:
            alpha = np.clip((distance - noise) / 14, 0, 1)
            coverage = np.mean(inset(alpha))
            if piece is None:
                if coverage > 0.22:
                    raise ValueError("На снимке видна фигура там, где в образце пустая клетка. Проверьте позицию и ориентацию.")
                continue
            if coverage < 0.12:
                raise ValueError("На снимке отсутствует фигура из образца. Проверьте позицию и границы доски.")
            samples.append((piece.symbol(), cell, alpha))
        previous = self.symbols, self.alpha, self.foreground, self.learned
        self._load(samples)
        self.learned = True
        try:
            if self.read(image, white_bottom) != reference.board_fen():
                raise ValueError("Образец не совпадает с доской. Проверьте позицию и ориентацию.")
        except ValueError:
            self.symbols, self.alpha, self.foreground, self.learned = previous
            self.tile_cache = []
            raise

    def save(self, path):
        with path.with_suffix(".tmp").open("wb") as file:
            np.savez_compressed(file, symbols=self.symbols, alpha=self.alpha, foreground=self.foreground)
        path.with_suffix(".tmp").replace(path)

    def load(self, path):
        with np.load(path, allow_pickle=False) as data:
            symbols = tuple(data["symbols"].tolist())
            alpha = data["alpha"]
            foreground = data["foreground"]
        count = len(symbols)
        side = SIZE - MARGIN * 2
        if (not 13 <= count <= 33 or symbols[0] != "." or set(symbols[1:]) != set(SYMBOLS)
                or alpha.shape != (count, side, side, 1)
                or foreground.shape != (count, side, side, 3)
                or not np.isfinite(alpha).all() or not np.isfinite(foreground).all()):
            raise ValueError("Файл темы повреждён.")
        self.symbols, self.alpha, self.foreground = symbols, alpha, foreground
        self.learned = True
        self.tile_cache = []

    def read(self, image, white_bottom):
        layout = chess.Board.empty()
        uncertain = []
        cache = []
        tiles = cells(image, dtype=np.uint8)
        for index, (square, tile) in enumerate(zip(screen_order(white_bottom), tiles)):
            pixels = tile.tobytes()
            if index < len(self.tile_cache) and self.tile_cache[index][0] == pixels:
                _, symbol, uncertain_cell = self.tile_cache[index]
            else:
                symbol, uncertain_cell = self.match_cell(tile.astype(np.float32))
            cache.append((pixels, symbol, uncertain_cell))
            if uncertain_cell:
                uncertain.append(chess.square_name(square))
            if symbol != ".":
                layout.set_piece_at(square, chess.Piece.from_symbol(symbol))
        self.tile_cache = cache
        if uncertain:
            raise ValueError("Нечётко видны поля " + ", ".join(uncertain[:6]) + ".")
        return layout.board_fen()

    def match_cell(self, cell):
        bg = background(cell)
        predicted = self.foreground + (1 - self.alpha) * bg
        center = inset(cell)
        scores = self.score_cell(predicted, center)
        best, uncertain = self.best_match(scores)
        if uncertain or (self.symbols[best] not in ("K", "k") and scores[best] > 12):
            king = self.match_king_body(predicted, center, scores, best, uncertain)
            if king is not None:
                return king, False
        if uncertain:
            # Recover a small shift in an older profile or in a rendered sprite.
            for radius in (1, 2):
                for dy in range(-radius, radius + 1):
                    for dx in range(-radius, radius + 1):
                        if max(abs(dx), abs(dy)) != radius:
                            continue
                        shifted = cell[MARGIN + dy:SIZE - MARGIN + dy,
                                       MARGIN + dx:SIZE - MARGIN + dx]
                        penalty = 1.2 * (abs(dx) + abs(dy))
                        scores = np.minimum(scores, self.score_cell(predicted, shifted) + penalty)
                best, uncertain = self.best_match(scores)
                if not uncertain:
                    break
        return self.symbols[best], uncertain

    def match_king_body(self, predicted, cell, full_scores, full_best, uncertain):
        # Hats can replace the head and even the shoulders. Only use the
        # remaining shape when it distinguishes a king from every other piece.
        for fraction in (0.43, 0.53):
            top = round(cell.shape[0] * fraction)
            scores = self.score_cell(predicted[:, top:, :], cell[top:, :])
            king = int(np.argmin(scores))
            if self.symbols[king] not in ("K", "k"):
                continue
            score = scores[king]
            alternative = self.other_symbol_score(scores, king)
            if score <= 14 and alternative - score >= 7.5 and score <= alternative * 0.68:
                if uncertain or full_scores[king] <= full_scores[full_best] + 14:
                    return self.symbols[king]
        return None

    @staticmethod
    def score_cell(predicted, cell):
        # Limit the impact of a small overlaid coordinate label or blemish.
        return np.minimum(np.abs(predicted - cell), 105).mean(axis=(1, 2, 3))

    def best_match(self, scores):
        best = int(np.argmin(scores))
        alternative = self.other_symbol_score(scores, best)
        score = scores[best]
        # A learned piece can have a higher residual on a new square color,
        # especially its antialiased outline. Require stronger separation
        # from both empty and other pieces before accepting that residual.
        distinctive = (self.learned and self.symbols[best] != "." and score <= 25
                       and alternative - score >= 6 and score <= alternative * 0.74
                       and score <= scores[0] * 0.72)
        uncertain = (score > 16 and not distinctive) or (alternative - score < 1.1 and score > 4)
        return best, uncertain

    def other_symbol_score(self, scores, index):
        return min(score for score, symbol in zip(scores, self.symbols) if symbol != self.symbols[index])


def board_from_layout(layout, white_to_move):
    if layout == chess.STARTING_BOARD_FEN:
        return chess.Board()
    board = chess.Board(f"{layout} {'w' if white_to_move else 'b'} - - 0 1")
    if not board.is_valid():
        raise ValueError("Не получается легальная позиция. Проверьте очередь хода, ориентацию и границы.")
    return board


def oriented_layout(screen_layout, white_bottom):
    # Reversing ranks and the contents of each rank rotates a placement 180°.
    return screen_layout if white_bottom else screen_layout[::-1]


def placement_masks(board):
    return (board.occupied_co[chess.WHITE], board.occupied_co[chess.BLACK],
            board.pawns, board.knights, board.bishops, board.rooks, board.queens, board.kings)


def next_position(board, layout, allow_reply=False, allow_third=False):
    if layout == board.board_fen():
        return board
    target = placement_masks(chess.Board(f"{layout} w - - 0 1"))
    candidate = board.copy()
    limit = 3 if allow_third else 2 if allow_reply else 1

    def continuations(remaining):
        masks = placement_masks(candidate)
        if remaining == 0:
            if masks == target:
                yield candidate.copy()
            return
        changed = 0
        for actual, expected in zip(masks, target):
            changed |= actual ^ expected
        if changed.bit_count() > remaining * 4:
            return
        for move in list(candidate.legal_moves):
            if remaining == 1 and not candidate.chess960 and not (
                changed & chess.BB_SQUARES[move.from_square]
                and changed & chess.BB_SQUARES[move.to_square]
            ):
                continue
            candidate.push(move)
            yield from continuations(remaining - 1)
            candidate.pop()

    for length in range(1, limit + 1):
        paths = continuations(length)
        found = next(paths, None)
        if found is None:
            continue
        state = found.turn, found.castling_rights, found.ep_square if found.has_legal_en_passant() else None
        equivalent = False
        for other in paths:
            other_state = (other.turn, other.castling_rights,
                           other.ep_square if other.has_legal_en_passant() else None)
            if length < 3 or other_state != state:
                return None
            equivalent = True
            found.halfmove_clock = min(found.halfmove_clock, other.halfmove_clock)
        if equivalent:
            # Only the resulting opening position is known when move orders coincide.
            found.clear_stack()
        return found
    return None


def follow_position(board, layout):
    ended = board.is_game_over()
    if not ended:
        candidate = next_position(board, layout, allow_reply=True, allow_third=board.fullmove_number <= 4)
        if candidate is not None:
            return candidate, False
    if layout == chess.STARTING_BOARD_FEN:
        return chess.Board(), True
    if ended:
        candidate = next_position(chess.Board(), layout, allow_reply=True, allow_third=True)
        if candidate is not None:
            return candidate, True
    return None, False


class AmbiguousCapture(ValueError):
    def __init__(self, candidates):
        super().__init__("Позиция распознана. Ожидаю следующий ход, чтобы уточнить очередь или ориентацию.")
        self.candidates = candidates


def highlighted_move(image, screen_layout):
    colors = np.stack([background(cell) for cell in cells(image)])
    parity = np.array([(i // 8 + i % 8) % 2 for i in range(64)])
    marked = []
    for side in (0, 1):
        indices = np.flatnonzero(parity == side)
        group = colors[indices]
        typical = np.median(group, axis=0)
        distance = np.max(np.abs(group - typical), axis=1)
        threshold = max(24, np.percentile(distance, 75) * 2.5 + 6)
        marked.extend(indices[distance >= threshold])
    if len(marked) != 2:
        return None
    order = screen_order(True)
    first, second = (order[i] for i in marked)
    board = chess.Board(f"{screen_layout} w - - 0 1")
    if board.piece_at(first) is not None:
        first, second = second, first
    if board.piece_at(first) is None and board.piece_at(second) is not None:
        return first, second
    return None


def matches_highlight(board, white_bottom, move):
    origin, destination = move if white_bottom else tuple(63 - square for square in move)
    piece = board.piece_at(destination)
    if piece is None or piece.color == board.turn or board.piece_at(origin) is not None:
        return False
    dx = abs(chess.square_file(destination) - chess.square_file(origin))
    dy = chess.square_rank(destination) - chess.square_rank(origin)
    if piece.piece_type == chess.PAWN:
        forward = dy if piece.color else -dy
        if forward == 1:
            return dx <= 1
        start_rank = 1 if piece.color else 6
        return (forward == 2 and dx == 0 and chess.square_rank(origin) == start_rank
                and board.piece_at((origin + destination) // 2) is None)
    if piece.piece_type == chess.KNIGHT:
        return (dx, abs(dy)) in ((1, 2), (2, 1))
    if piece.piece_type == chess.KING:
        if max(dx, abs(dy)) == 1:
            return True
        if dy == 0 and dx == 2 and chess.square_file(origin) == 4:
            home = 0 if piece.color else 7
            rook_square = destination + (1 if destination < origin else -1)
            return chess.square_rank(origin) == home and board.piece_at(rook_square) == chess.Piece(chess.ROOK, piece.color)
        return False
    if chess.between(origin, destination) & board.occupied:
        return False
    straight, diagonal = dx == 0 or dy == 0, dx == abs(dy)
    return ((piece.piece_type in (chess.ROOK, chess.QUEEN) and straight)
            or (piece.piece_type in (chess.BISHOP, chess.QUEEN) and diagonal))


def pawns_near_home(board):
    low = chess.BB_RANK_2 | chess.BB_RANK_3
    high = chess.BB_RANK_6 | chess.BB_RANK_7
    white = board.pawns & board.occupied_co[chess.WHITE]
    black = board.pawns & board.occupied_co[chess.BLACK]
    near = ((white & low) | (black & high)).bit_count()
    far = ((white & high) | (black & low)).bit_count()
    return near >= 4 and near - far >= 3


def continue_capture(candidates, screen_layout):
    for allow_reply in (False, True):
        matches = []
        for white, previous in candidates:
            layout = oriented_layout(screen_layout, white)
            if layout != previous.board_fen():
                board = next_position(previous, layout, allow_reply=allow_reply)
                if board is not None:
                    matches.append((white, board))
        if matches:
            return matches
    return []


def restore_en_passant(board, white_bottom, move):
    origin, destination = move if white_bottom else tuple(63 - square for square in move)
    if abs(origin - destination) == 16 and board.piece_type_at(destination) == chess.PAWN:
        board.ep_square = (origin + destination) // 2
        if not board.has_legal_en_passant():
            board.ep_square = None


def capture_position(screen_layout, white_to_move, orientations, previous=None, preferred=None,
                     highlight=None):
    layouts = [(white, oriented_layout(screen_layout, white)) for white in orientations]
    if previous is not None:
        continuous = [(white, follow_position(previous, layout)[0]) for white, layout in layouts]
        matches = [(white, board) for white, board in continuous if board is not None]
        if len(matches) == 1:
            return matches[0]

    opening = chess.Board()
    for white, layout in layouts:
        board = next_position(opening, layout, allow_reply=True, allow_third=True)
        if board is not None:
            return white, board

    valid = []
    turns = (chess.WHITE, chess.BLACK) if white_to_move is None else (white_to_move,)
    for white, layout in layouts:
        for turn in turns:
            try:
                board = board_from_layout(layout, turn)
            except ValueError:
                continue
            valid.append((white, board))
    if highlight is not None:
        highlighted = [(white, board) for white, board in valid if matches_highlight(board, white, highlight)]
        if highlighted:
            valid = highlighted
            for white, board in valid:
                restore_en_passant(board, white, highlight)
    if len({white for white, _ in valid}) > 1:
        plausible = [(white, board) for white, board in valid if pawns_near_home(board)]
        if plausible:
            valid = plausible
    if preferred is not None and len({white for white, _ in valid}) > 1:
        valid = [(white, board) for white, board in valid if white == preferred]
    if len(valid) == 1:
        return valid[0]
    if valid:
        raise AmbiguousCapture(valid)
    raise ValueError("Позиция не проходит проверку. Проверьте цвет снизу и чей ход.")
