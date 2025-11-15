import os
import math
import time
import random
from dataclasses import dataclass
from typing import List, Tuple, Optional, Dict
from collections import Counter, defaultdict
import ast

from AnagramSolver import (
    build_candidates_for_letters,
    is_valid_word_any,
    is_valid_four_letter_word_any,
    is_common_word,
    clear_caches,
)

# ---------- global config & logger ----------

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

base_path = os.environ.get(
    "BONGO_BASE_PATH",
    os.path.join(BASE_DIR, "references"),
)
VERBOSE: bool = bool(int(os.getenv("BONGO_VERBOSE", "0")))

TOP_N: int = 25

ROW_SCORE_FRACTION: float = float(os.getenv("BONGO_ROW_SCORE_FRACTION", "0.3"))

START_WORDS_DEFAULT: int = int(os.getenv("BONGO_START_WORDS", "20"))

SEED = os.getenv("BONGO_SEED")
if SEED is not None:
    random.seed(int(SEED))


def log(msg: str):
    if VERBOSE:
        print(msg)


# ---------- board metadata ----------

@dataclass
class RowConfig:
    letter_mults: List[int]
    word_mult: int = 1
    bonus_col_index: Optional[int] = None


letter_bank: List[str] = []
letter_values: Dict[str, int] = {}
board_rows: List[RowConfig] = []

INITIAL_TILE_COUNT: int = 0
BOARD_CAPACITY: int = 0

PROGRESS_EVERY_N_BOARDS = 50


def main(
    verbose: Optional[bool] = None,
    top_n: Optional[int] = None,
    max_seconds: Optional[float] = None,
    max_nodes: Optional[int] = None,
):
    """
    Entry point.

    - Loads globals from reference files.
    - Runs an on-the-fly search for the best-scoring boards.
    - Keeps a fixed-size leaderboard (TOP_N) of the best boards seen.
    - No txt saving; results are in-memory only.
    - Obeys optional time/node budgets via max_seconds / max_nodes.
    """
    global VERBOSE, TOP_N
    if verbose is not None:
        VERBOSE = verbose
    if top_n is not None:
        TOP_N = top_n

    log(f"[main] Starting with base_path={base_path}, TOP_N={TOP_N}")

    load_globals(base_path)

    leaderboard = search_top_boards(
        max_seconds=max_seconds,
        max_nodes=max_nodes,
    )

    print_leaderboard(leaderboard)

    log("[main] Done.")

    clear_caches()

    return leaderboard


# ---------- core search using RowConfig + leaderboard ----------

def search_top_boards(
    max_seconds: Optional[float] = None,
    max_nodes: Optional[int] = None,
) -> List[Tuple[int, List[str]]]:
    """
    On-the-fly backtracking search (anytime).

    - Builds candidate words once (from AnagramSolver), using only the
      COMMON word list, and assuming blanks are represented by '?' tiles
      in the letter bank (but not in the candidate words).
    - Recursively assigns a word to each row (0..num_rows-1).
    - Maintains remaining tiles (including '?') in a Counter.
    - Scores incrementally row-by-row using RowConfig, with blanks worth 0.
    - At depth == number of rows:
        * Requires the correct number of unused tiles, derived from
          INITIAL_TILE_COUNT and BOARD_CAPACITY.
        * Requires a valid bonus word (from ALL words, via *_any validators).
        * Scores the bonus word, with any letters that came from blanks
          worth 0 here as well.
        * Inserts the board into the TOP_N leaderboard (if good enough).
    - Uses a bonus-aware, letter-based optimistic upper bound that depends
      on the *actual* remaining letters and multipliers.
    - Obeys optional time/node budgets and can be stopped at any point,
      returning the best boards found so far.
    """
    if not letter_bank:
        raise RuntimeError("Globals not loaded: letter_bank is empty. Did you call load_globals()?")

    if not board_rows:
        raise RuntimeError("Globals not loaded: board_rows is empty. Did you call load_globals()?")

    candidates, word_counters = build_candidates_for_letters(letter_bank)
    if not candidates:
        log("[search_top_boards] No candidate words available for this letter bank.")
        return []

    remaining = Counter(ch.lower() for ch in letter_bank)

    num_rows = len(board_rows)
    used = [False] * len(candidates)

    leaderboard: List[Tuple[int, List[str]]] = []
    best_score: int = -1
    boards_seen = 0
    leaderboard_updates = 0

    nodes_visited = 0
    start_time = time.monotonic()
    timed_out = False

    row_word_scores: List[List[int]] = [
        [score_word(word, row_cfg) for word in candidates]
        for row_cfg in board_rows
    ]

    word_potential: List[int] = [
        max(row_scores[i] for row_scores in row_word_scores)
        for i in range(len(candidates))
    ]

    buckets: Dict[int, List[int]] = defaultdict(list)
    for i, p in enumerate(word_potential):
        band = p // 10
        buckets[band].append(i)

    candidate_order: List[int] = []
    for band in sorted(buckets.keys(), reverse=True):
        group = buckets[band]
        random.shuffle(group)
        candidate_order.extend(group)

    row_candidate_orders: List[List[int]] = []
    for row_idx, row_cfg in enumerate(board_rows):
        b_idx = row_cfg.bonus_col_index
        if b_idx is None:
            row_candidate_orders.append(candidate_order.copy())
        else:
            eligible: List[int] = []
            for i in candidate_order:
                if len(candidates[i]) <= b_idx:
                    continue
                eligible.append(i)
            row_candidate_orders.append(eligible)

    max_row_score: List[int] = _precompute_max_row_scores(row_word_scores)

    min_row_score: List[int] = [
        int(max_row_score[r] * ROW_SCORE_FRACTION) for r in range(num_rows)
    ]

    max_letter_value = max(letter_values.values()) if letter_values else 0
    max_bonus_base = max_letter_value * 5
    max_bonus_score = math.ceil(max_bonus_base * 1.3)

    bonus_rows = [i for i, row in enumerate(board_rows) if row.bonus_col_index is not None]
    max_bonus_row = max(bonus_rows) if bonus_rows else -1

    future_slots_by_row_start: List[List[int]] = []
    for start in range(num_rows + 1):
        slots: List[int] = []
        for r in range(start, num_rows):
            row = board_rows[r]
            for mult in row.letter_mults:
                slots.append(mult * row.word_mult)
        slots.sort(reverse=True)
        future_slots_by_row_start.append(slots)

    def max_future_from_letters(row_index: int, remaining_letters: Counter) -> int:
        """
        State-aware upper bound on future row scores, using only the
        actual remaining letters and the multipliers of the remaining slots.

        We approximate the "all future words common" case by multiplying
        by 1.3 at the end, consistent with the common-word bonus.
        """
        slots = future_slots_by_row_start[row_index]
        if not slots or not remaining_letters:
            return 0

        vals: List[int] = []
        for ch, cnt in remaining_letters.items():
            v = letter_values.get(ch, 0)
            if v <= 0:
                continue
            vals.extend([v] * cnt)

        if not vals:
            return 0

        vals.sort(reverse=True)

        total = 0
        for v, s in zip(vals, slots):
            total += v * s

        return math.ceil(total * 1.3)

    def current_worst_in_leaderboard() -> int:
        """
        Return the current worst score in the leaderboard, or -inf-like if not full.
        """
        if len(leaderboard) < TOP_N:
            return float("-inf")
        return leaderboard[-1][0]

    def optimistic_upper_bound(
        row_index: int,
        current_score: int,
        bonus_possible: bool,
        remaining_letters: Counter,
    ) -> int:
        """
        State-aware optimistic upper bound:
          current_score
        + best possible future rows given remaining letters and slots
        + potential bonus word if still feasible.
        """
        future_rows_part = max_future_from_letters(row_index, remaining_letters)
        bonus_part = max_bonus_score if bonus_possible else 0
        return current_score + future_rows_part + bonus_part

    def update_leaderboard(score: int, board_words: List[str]) -> None:
        """
        Maintain a sorted list of the top-N boards by score.
        Log:
          - A single line when any new set makes it onto the leaderboard.
          - A distinct line when a new #1 is found.
          - Full leaderboard every 25 such updates (if VERBOSE).
        """
        nonlocal best_score, leaderboard_updates

        old_worst = leaderboard[-1][0] if leaderboard else float("-inf")
        inserted = False

        if len(leaderboard) < TOP_N:
            leaderboard.append((score, board_words.copy()))
            inserted = True
        else:
            if score <= leaderboard[-1][0]:
                return
            leaderboard.append((score, board_words.copy()))
            inserted = True

        if not inserted:
            return

        leaderboard.sort(key=lambda x: x[0], reverse=True)
        del leaderboard[TOP_N:]

        leaderboard_updates += 1

        if score > best_score:
            best_score = score
            log(
                f"[leaderboard] NEW #1  (score={score}) -> "
                f"{' '.join(board_words)}"
            )
        elif score > old_worst:
            log(
                f"[leaderboard] New entry (score={score}) -> "
                f"{' '.join(board_words)}"
            )

        if VERBOSE and leaderboard_updates % 25 == 0:
            print_leaderboard(leaderboard)

    def backtrack(
        row_index: int,
        current_score: int,
        current_words: List[str],
        bonus_possible: bool,
        current_blank_reqs: List[Dict[str, int]],
    ):
        nonlocal boards_seen, remaining, nodes_visited, timed_out

        if timed_out:
            return

        nodes_visited += 1
        if max_nodes is not None and nodes_visited >= max_nodes:
            timed_out = True
            return

        if max_seconds is not None and (time.monotonic() - start_time) >= max_seconds:
            timed_out = True
            return

        if row_index == num_rows:
            unused_tiles = sum(remaining.values())

            required_unused = max(INITIAL_TILE_COUNT - BOARD_CAPACITY, 0)

            if unused_tiles != required_unused:
                return

            if not bonus_possible:
                return

            bonus_word = check_bonus_word(current_words)
            if not bonus_word:
                return

            bonus_score = score_bonus_word_with_blanks(
                current_words,
                current_blank_reqs,
                bonus_word,
            )
            total_score = current_score + bonus_score

            boards_seen += 1

            update_leaderboard(total_score, current_words)
            return

        worst_needed = current_worst_in_leaderboard()
        upper_bound = optimistic_upper_bound(
            row_index,
            current_score,
            bonus_possible,
            remaining,
        )
        if upper_bound <= worst_needed:
            return

        for i in row_candidate_orders[row_index]:
            if used[i]:
                continue

            base_row_score = row_word_scores[row_index][i]
            if base_row_score < min_row_score[row_index]:
                continue

            wc = word_counters[i]

            blank_reqs = compute_blank_requirements(
                candidates[i],
                wc,
                remaining,
            )
            if blank_reqs is None:
                continue

            real_usage: Dict[str, int] = {}
            total_blanks_used = sum(blank_reqs.values())

            for ch, needed in wc.items():
                blanks_for_ch = blank_reqs.get(ch, 0)
                real_used = needed - blanks_for_ch
                if real_used > 0:
                    real_usage[ch] = real_used
                    remaining[ch] -= real_used
                    if remaining[ch] == 0:
                        del remaining[ch]

            if total_blanks_used > 0:
                remaining["?"] -= total_blanks_used
                if remaining["?"] == 0:
                    del remaining["?"]

            used[i] = True
            current_words.append(candidates[i])
            current_blank_reqs.append(blank_reqs)

            row_cfg = board_rows[row_index]
            row_score = score_word_with_blanks(
                candidates[i],
                row_cfg,
                blank_reqs,
            )

            new_bonus_possible = bonus_possible
            if bonus_possible and max_bonus_row != -1 and row_index >= max_bonus_row:
                bw = check_bonus_word(current_words)
                if not bw:
                    new_bonus_possible = False

            backtrack(
                row_index + 1,
                current_score + row_score,
                current_words,
                new_bonus_possible,
                current_blank_reqs,
            )

            current_words.pop()
            current_blank_reqs.pop()

            for ch, real_used in real_usage.items():
                remaining[ch] = remaining.get(ch, 0) + real_used

            if total_blanks_used > 0:
                remaining["?"] = remaining.get("?", 0) + total_blanks_used

            used[i] = False

            if timed_out:
                return

    initial_bonus_possible = bool(bonus_rows)

    start_words_limit = START_WORDS_DEFAULT
    start_indices = row_candidate_orders[0][:start_words_limit] if row_candidate_orders else []

    if not start_indices:
        backtrack(0, 0, [], initial_bonus_possible, [])
    else:
        for idx in start_indices:
            if timed_out:
                break
            if used[idx]:
                continue

            base_row_score = row_word_scores[0][idx]
            if base_row_score < min_row_score[0]:
                continue

            wc = word_counters[idx]

            blank_reqs = compute_blank_requirements(candidates[idx], wc, remaining)
            if blank_reqs is None:
                continue

            real_usage: Dict[str, int] = {}
            total_blanks_used = sum(blank_reqs.values())

            for ch, needed in wc.items():
                blanks_for_ch = blank_reqs.get(ch, 0)
                real_used = needed - blanks_for_ch
                if real_used > 0:
                    real_usage[ch] = real_used
                    remaining[ch] -= real_used
                    if remaining[ch] == 0:
                        del remaining[ch]

            if total_blanks_used > 0:
                remaining["?"] -= total_blanks_used
                if remaining["?"] == 0:
                    del remaining["?"]

            used[idx] = True
            first_word = candidates[idx]
            current_words = [first_word]
            current_blank_reqs: List[Dict[str, int]] = [blank_reqs]

            row_cfg0 = board_rows[0]
            row_score0 = score_word_with_blanks(first_word, row_cfg0, blank_reqs)

            new_bonus_possible = initial_bonus_possible
            if initial_bonus_possible and max_bonus_row == 0:
                bw = check_bonus_word(current_words)
                if not bw:
                    new_bonus_possible = False

            backtrack(
                1,
                row_score0,
                current_words,
                new_bonus_possible,
                current_blank_reqs,
            )

            for ch, real_used in real_usage.items():
                remaining[ch] = remaining.get(ch, 0) + real_used

            if total_blanks_used > 0:
                remaining["?"] = remaining.get("?", 0) + total_blanks_used

            used[idx] = False

    reason = "timeout" if timed_out else "exhaustive"
    log(
        f"[search_top_boards] Search {reason}. "
        f"boards_seen={boards_seen}, best_score={best_score}, "
        f"leaderboard_size={len(leaderboard)}, nodes_visited={nodes_visited}"
    )
    return leaderboard


def _precompute_max_row_scores(row_word_scores: List[List[int]]) -> List[int]:
    """
    For each row, compute the maximum score any single word could get
    on that row (ignoring letter availability and bonus word).
    Used for per-row thresholds, not for the global upper bound.
    """
    if not row_word_scores:
        return []

    max_scores = [max(scores) if scores else 0 for scores in row_word_scores]
    return max_scores


def score_word_with_blanks(
    word: str,
    row_cfg: RowConfig,
    blank_requirements: Dict[str, int],
) -> int:
    """
    Score a word on a given row, taking into account that some of its
    letters are actually blanks ('?') with value 0.

    blank_requirements: dict mapping letter -> how many of that letter
    are actually blanks in this word placement.

    We greedily assign blanks to the lowest-multiplier positions for
    that letter to get the *maximum* possible score, which matches how
    an optimal player would place them.
    """
    letter_mults = row_cfg.letter_mults
    if len(letter_mults) < len(word):
        effective_mults = letter_mults + [1] * (len(word) - len(letter_mults))
    else:
        effective_mults = letter_mults[:len(word)]

    positions_by_letter: Dict[str, List[Tuple[int, int]]] = {}
    for idx, (ch, mult) in enumerate(zip(word, effective_mults)):
        positions_by_letter.setdefault(ch, []).append((mult, idx))

    is_blank = [False] * len(word)
    for ch, blanks_for_ch in blank_requirements.items():
        if blanks_for_ch <= 0:
            continue
        positions = positions_by_letter.get(ch, [])
        if not positions:
            continue

        positions_sorted = sorted(positions, key=lambda x: x[0])
        for mult, idx in positions_sorted[:blanks_for_ch]:
            is_blank[idx] = True

    base = 0
    for idx, (ch, mult) in enumerate(zip(word, effective_mults)):
        if is_blank[idx]:
            continue
        val = letter_values.get(ch.lower(), 0)
        base += val * mult

    base *= row_cfg.word_mult

    if is_common_word(word):
        base += math.ceil(base * 0.3)

    return base


def is_position_blank(
    word: str,
    row_cfg: RowConfig,
    blank_requirements: Dict[str, int],
    pos_index: int,
) -> bool:
    """
    Return True if the character at word[pos_index] is one of the blanks
    used for this word placement (i.e., comes from a '?' tile).
    """
    if pos_index < 0 or pos_index >= len(word):
        return False

    letter_mults = row_cfg.letter_mults
    if len(letter_mults) < len(word):
        effective_mults = letter_mults + [1] * (len(word) - len(letter_mults))
    else:
        effective_mults = letter_mults[:len(word)]

    ch = word[pos_index]
    blanks_for_ch = blank_requirements.get(ch, 0)
    if blanks_for_ch <= 0:
        return False

    positions: List[Tuple[int, int]] = []
    for idx, (c, mult) in enumerate(zip(word, effective_mults)):
        if c == ch:
            positions.append((mult, idx))

    if not positions:
        return False

    positions_sorted = sorted(positions, key=lambda x: x[0])
    blank_indices = {idx for _, idx in positions_sorted[:blanks_for_ch]}
    return pos_index in blank_indices


def score_bonus_word_with_blanks(
    words: List[str],
    blank_reqs_per_row: List[Dict[str, int]],
    bonus_word: str,
) -> int:
    """
    Score the vertical bonus word, making sure any letters that
    came from blanks on their rows are worth 0 points here as well.
    """
    if not board_rows:
        return 0

    bonus_chars: List[str] = []
    bonus_is_blank: List[bool] = []

    for row_idx, (row_cfg, word) in enumerate(zip(board_rows, words)):
        idx = row_cfg.bonus_col_index
        if idx is None:
            continue
        if idx >= len(word):
            return 0

        ch = word[idx]
        bonus_chars.append(ch)

        blank_reqs = blank_reqs_per_row[row_idx] if row_idx < len(blank_reqs_per_row) else {}
        is_blank_here = is_position_blank(word, row_cfg, blank_reqs, idx)
        bonus_is_blank.append(is_blank_here)

    constructed_bonus = "".join(bonus_chars)

    if constructed_bonus != bonus_word:
        log(
            f"[score_bonus_word_with_blanks] WARNING: constructed_bonus='{constructed_bonus}' "
            f"!= bonus_word='{bonus_word}'"
        )

    base = 0
    for ch, is_blank_here in zip(constructed_bonus, bonus_is_blank):
        if is_blank_here:
            continue
        val = letter_values.get(ch.lower(), 0)
        base += val

    if is_common_word(constructed_bonus):
        base += math.ceil(base * 0.3)

    return base


def compute_blank_requirements(
    word: str,
    word_counter: Counter,
    remaining_counter: Counter,
) -> Optional[Dict[str, int]]:
    """
    Determine how many blanks ('?') are required to form this word
    from the remaining tiles.

    Returns:
        - dict {letter -> blanks_used_for_that_letter} if possible
        - None if impossible even with all available '?' tiles
    """
    wildcards_available = remaining_counter.get("?", 0)
    missing_by_letter: Dict[str, int] = {}
    missing_total = 0

    for ch, needed in word_counter.items():
        have = remaining_counter.get(ch, 0)
        if needed > have:
            missing = needed - have
            missing_total += missing
            missing_by_letter[ch] = missing
            if missing_total > wildcards_available:
                return None

    return missing_by_letter


# ---------- leaderboard printing / inspection ----------

def print_leaderboard(leaderboard: List[Tuple[int, List[str]]]) -> None:
    """
    Pretty-print the current leaderboard of best boards.
    """
    if not leaderboard:
        print("\nNo boards found.\n")
        return

    print("\n" + "=" * 50)
    print(f" CURRENT TOP {len(leaderboard)} BOARDS ")
    print("=" * 50)
    for rank, (score, words) in enumerate(leaderboard, start=1):
        print(f"{rank:2d}. {score:5d}  {' '.join(words)}")
    print("=" * 50 + "\n")


# ---------- loading globals & board metadata ----------

def load_globals(base_path: str):
    global letter_bank, letter_values, board_rows, INITIAL_TILE_COUNT, BOARD_CAPACITY

    letter_bank_path = os.path.join(base_path, "LetterBank.txt")
    letter_values_path = os.path.join(base_path, "LetterValues.yaml")
    table_format_path = os.path.join(base_path, "TableFormat.txt")

    letter_bank = load_letterbank(letter_bank_path)
    letter_values = load_letter_values(letter_values_path)
    board_rows = load_board_rows(table_format_path)

    INITIAL_TILE_COUNT = len(letter_bank)

    BOARD_CAPACITY = sum(len(r.letter_mults) for r in board_rows)


def load_board_rows(path: str) -> List[RowConfig]:
    """
    Parse TableFormat.txt into a list of RowConfig objects.

    - '_' and '-' => letter multiplier 1
    - '2' => letter multiplier 2
    - '3' => letter multiplier 3
    - 'bonus_col_index' is the column where '-' appears (if any) in that row.
    - word_mult is set to 1 for now (no word-level bonuses encoded).
    """
    char_map = {"_": 1, "-": 1, "2": 2, "3": 3}
    rows: List[RowConfig] = []

    with open(path, "r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue

            letter_mults = [char_map[ch] for ch in line]

            bonus_col_index = line.index("-") if "-" in line else None

            rows.append(
                RowConfig(
                    letter_mults=letter_mults,
                    word_mult=1,
                    bonus_col_index=bonus_col_index,
                )
            )

    return rows


def load_letterbank(path: str):
    with open(path, "r") as f:
        line = f.read().strip()
    return list(line)


def load_letter_values(path: str):
    values: Dict[str, int] = {}

    with open(path, "r") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line:
                continue

            if line.startswith("- [") and line.endswith("]"):
                inner = line[1:].strip()
                letter_list = ast.literal_eval(inner)
                if not (isinstance(letter_list, (list, tuple)) and len(letter_list) == 2):
                    raise ValueError(
                        f"[load_letter_values] Unexpected YAML-style format: {repr(line)}"
                    )
                s, n = letter_list[0], letter_list[1]
                s = str(s).strip()
            else:
                parts = line.split(",")
                if len(parts) != 2:
                    raise ValueError(
                        f"[load_letter_values] Unexpected CSV format: {repr(line)}"
                    )
                s, n = parts[0].strip(), parts[1].strip()

            key = s.lower()
            val = int(n)
            values[key] = val

    return values


# ---------- per-word scoring using RowConfig (simple, no blanks) ----------

def check_bonus_word(words: List[str]) -> Optional[str]:
    """
    Build and validate the vertical bonus word using board_rows' bonus_col_index.
    Returns the bonus word if valid (from ALL words), otherwise None.
    """
    if not board_rows:
        return None

    bonus_chars: List[str] = []

    for row_cfg, word in zip(board_rows, words):
        idx = row_cfg.bonus_col_index
        if idx is None:
            continue

        if idx >= len(word):
            return None

        bonus_chars.append(word[idx])

    if not bonus_chars:
        return None

    bonus_word = "".join(bonus_chars)

    if len(bonus_word) == 5:
        valid = is_valid_word_any(bonus_word)
    elif len(bonus_word) == 4:
        valid = is_valid_four_letter_word_any(bonus_word)
    else:
        return None

    return bonus_word if valid else None


def score_word(word: str, row_cfg: RowConfig) -> int:
    """
    Simple scoring of a single word using the given RowConfig:
      - Apply letter multipliers.
      - Apply word multiplier.
      - Apply 'common word' bonus (+30% rounded up) to the final word value.

    This version does NOT know which letters came from blanks. It assumes
    letter_values['?'] == 0 but will treat letters themselves at face value.
    Used for heuristics and get_score().
    """
    letter_mults = row_cfg.letter_mults
    if len(letter_mults) < len(word):
        effective_mults = letter_mults + [1] * (len(word) - len(letter_mults))
    else:
        effective_mults = letter_mults[:len(word)]

    base = 0
    for multiplier, letter in zip(effective_mults, word):
        lookup_key = letter.lower()
        letter_value = letter_values.get(lookup_key, 0)
        base += letter_value * multiplier

    base *= row_cfg.word_mult

    if is_common_word(word):
        base += math.ceil(base * 0.3)

    return base


def get_score(words: List[str]) -> int:
    """
    One-shot scoring function for a complete board, using precomputed RowConfig
    and the same bonus-word logic as the main search, but WITHOUT tracking
    exact blank positions. This may slightly overvalue boards with blanks.

    Useful for quick sanity checks; the main search uses the blank-aware
    scoring path for accuracy.
    """
    total = 0
    for row_cfg, word in zip(board_rows, words):
        total += score_word(word, row_cfg)

    bonus_word = check_bonus_word(words)
    if bonus_word:
        bonus_cfg = RowConfig(letter_mults=[1] * len(bonus_word), word_mult=1)
        total += score_word(bonus_word, bonus_cfg)

    return total


# ---------- permutations of 5 words (legacy helper) ----------

def get_permutations(five_words: List[str]) -> List[List[str]]:
    """
    Kept for any ad-hoc uses, but not used by the main search anymore.
    """
    result: List[List[str]] = []
    current: List[str] = []
    used: List[bool] = [False] * len(five_words)

    def backtrack():
        if len(current) == len(five_words):
            result.append(current.copy())
            return

        for i in range(len(five_words)):
            if used[i]:
                continue

            used[i] = True
            current.append(five_words[i])

            backtrack()

            used[i] = False
            current.pop()

    backtrack()
    return result


if __name__ == "__main__":
    main(verbose=True, max_seconds=None, max_nodes=None)
