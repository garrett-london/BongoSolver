from __future__ import annotations

import os
from collections import Counter
from functools import lru_cache
from typing import Iterable, List, Tuple, Dict, Set, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

LOCAL_WORDLIST_PATH: str = os.getenv(
    "LOCAL_WORDLIST_PATH",
    os.path.join(BASE_DIR, "word_ref", "words.txt"),
)

LOCAL_COMMON_WORDLIST_PATH: str = os.getenv(
    "LOCAL_COMMON_WORDLIST_PATH",
    os.path.join(BASE_DIR, "word_ref", "commonWords.txt"),
)

MIN_WORD_LEN: int = int(os.getenv("BONGO_MIN_WORD_LEN", "2"))
MAX_WORD_LEN: int = int(os.getenv("BONGO_MAX_WORD_LEN", "10"))

_ALL_WORDS: Optional[List[str]] = None
_COMMON_WORDS: Optional[List[str]] = None

_ALL_WORDS_SET: Optional[Set[str]] = None
_COMMON_WORDS_SET: Optional[Set[str]] = None

_ALL_WORDS_BY_LEN: Optional[Dict[int, Set[str]]] = None
_COMMON_WORDS_BY_LEN: Optional[Dict[int, Set[str]]] = None


def _load_word_list(path: str) -> List[str]:
    words: List[str] = []
    try:
        with open(path, "r") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                words.append(line.lower())
    except FileNotFoundError as e:
        raise RuntimeError(f"[AnagramSolver] Word list file not found: {path}") from e
    return words


def _ensure_wordlists_loaded() -> None:
    global _ALL_WORDS, _COMMON_WORDS, _ALL_WORDS_SET, _COMMON_WORDS_SET
    global _ALL_WORDS_BY_LEN, _COMMON_WORDS_BY_LEN

    if _ALL_WORDS is not None and _COMMON_WORDS is not None:
        return

    if _ALL_WORDS is None:
        _ALL_WORDS = _load_word_list(LOCAL_WORDLIST_PATH)
        _ALL_WORDS_SET = set(_ALL_WORDS)
        _ALL_WORDS_BY_LEN = {}
        for w in _ALL_WORDS:
            _ALL_WORDS_BY_LEN.setdefault(len(w), set()).add(w)

    if _COMMON_WORDS is None:
        _COMMON_WORDS = _load_word_list(LOCAL_COMMON_WORDLIST_PATH)
        _COMMON_WORDS_SET = set(_COMMON_WORDS)
        _COMMON_WORDS_BY_LEN = {}
        for w in _COMMON_WORDS:
            _COMMON_WORDS_BY_LEN.setdefault(len(w), set()).add(w)


def build_candidates_for_letters(
    letter_bank: Iterable[str],
) -> Tuple[List[str], List[Counter]]:
    _ensure_wordlists_loaded()
    assert _COMMON_WORDS is not None

    bank_counter = Counter(
        ch.lower() for ch in letter_bank
        if isinstance(ch, str) and ch.strip()
    )
    wildcard_count = bank_counter.get("?", 0)

    candidates: List[str] = []
    counters: List[Counter] = []

    for word in _COMMON_WORDS:
        if not (MIN_WORD_LEN <= len(word) <= MAX_WORD_LEN):
            continue

        wc = Counter(word)
        missing = 0
        for ch, needed in wc.items():
            have = bank_counter.get(ch, 0)
            if needed > have:
                missing += needed - have
                if missing > wildcard_count:
                    break
        else:
            candidates.append(word)
            counters.append(wc)

    return candidates, counters


@lru_cache(maxsize=None)
def is_common_word(word: str) -> bool:
    _ensure_wordlists_loaded()
    assert _COMMON_WORDS_SET is not None
    return word.lower() in _COMMON_WORDS_SET


@lru_cache(maxsize=None)
def is_valid_word(word: str) -> bool:
    _ensure_wordlists_loaded()
    assert _COMMON_WORDS_BY_LEN is not None
    w = word.lower()
    if len(w) != 5:
        return False
    return w in _COMMON_WORDS_BY_LEN.get(5, set())


@lru_cache(maxsize=None)
def is_valid_four_letter_word(word: str) -> bool:
    _ensure_wordlists_loaded()
    assert _COMMON_WORDS_BY_LEN is not None
    w = word.lower()
    if len(w) != 4:
        return False
    return w in _COMMON_WORDS_BY_LEN.get(4, set())


@lru_cache(maxsize=None)
def is_valid_word_any(word: str) -> bool:
    _ensure_wordlists_loaded()
    assert _ALL_WORDS_BY_LEN is not None
    w = word.lower()
    if len(w) != 5:
        return False
    return w in _ALL_WORDS_BY_LEN.get(5, set())


@lru_cache(maxsize=None)
def is_valid_four_letter_word_any(word: str) -> bool:
    _ensure_wordlists_loaded()
    assert _ALL_WORDS_BY_LEN is not None
    w = word.lower()
    if len(w) != 4:
        return False
    return w in _ALL_WORDS_BY_LEN.get(4, set())


def clear_caches() -> None:
    global _ALL_WORDS, _COMMON_WORDS
    global _ALL_WORDS_SET, _COMMON_WORDS_SET
    global _ALL_WORDS_BY_LEN, _COMMON_WORDS_BY_LEN

    _ALL_WORDS = None
    _COMMON_WORDS = None
    _ALL_WORDS_SET = None
    _COMMON_WORDS_SET = None
    _ALL_WORDS_BY_LEN = None
    _COMMON_WORDS_BY_LEN = None

    is_common_word.cache_clear()
    is_valid_word.cache_clear()
    is_valid_four_letter_word.cache_clear()
    is_valid_word_any.cache_clear()
    is_valid_four_letter_word_any.cache_clear()
