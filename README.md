# Bongo Solver

> **Disclaimer:**  
> This project is an unofficial fan tool. It is not affiliated with, sponsored by, or endorsed by Puzzmo or the creators of Bongo. All trademarks and game names are the property of their respective owners.

This tool is a fan-made, unofficial solver for a word puzzle known as **“Bongo”** available on the Puzzmo platform. 

Given:

- A tile bank for the puzzle (usually 26 tiles, with 25 used on the board and 1 left over, optionally including `?` blanks)  
- A board layout with letter multipliers and a designated bonus column  
- Letter values for each tile  

the solver searches for very high–scoring boards that obey all of the game’s constraints.

---

## READ THIS, I BEG
> **Note:** please

> **Note 2:** please

I wanted to add a quick note about what this project is and isn’t.

Before you assume this is either a “perfect solver” or pure vibe-coding, you should know:

1. This is a **heuristic solver** for a very combinatorial / NP-style problem.  
   - To keep it usable in reasonable time, I intentionally made tradeoffs that cut off parts of the search space. That means there are likely some high-scoring boards this will never see.
2. Because the puzzle updates daily, the priority here is **“find very strong boards fast”** rather than **“exhaustively prove we explored every possible board.”**  
   - In practice, it behaves a bit like gradient descent with a hand-rolled heuristic optimizer instead of a full exact search.  
   - The solver leans on pruning, a bias toward common words, and other heuristics to keep runtime sane and focus on promising regions of the search space.
3. The project is still evolving. The current structure is optimized for getting a working solver and iterating quickly, and there is plenty of room for refactoring and refinement over time.

This project is **functional**, but not “provably optimal.” It’s a work-in-progress tool that:

- Finds genuinely strong, high-scoring boards  
- Trades completeness for speed and practicality  
- Is intentionally open to better ideas, tuning, and smarter search strategies  

I plan to keep iterating on this. If you want to fork it and try new heuristics or search strategies, I’d genuinely love to see what you come up with.

### also:
> im literally trying my best

---

## Get Started

Steps:
1) Define word lists  
2) Provide game variables  
3) Run `BongoSolver.py`

### 1 - Define word Lists

The word lists used by this solver are **not** bundled in this repo.

This solver expects two word lists to be provided, which should be placed in the `BongoSolver/word_ref` directory:

- `BongoSolver/word_ref/words.txt`: A text file containing all valid words.
- `BongoSolver/word_ref/commonWords.txt`: A text file containing a subset of `words.txt` that you consider “common”.
  - This list must be a subset of the word list provided by `words.txt`. Words are treated as “common” if they appear in `commonWords.txt`, but are still validated against the full list.

These word lists should contain the words you want to reference, each on its own line. Any simple decorators (quotes, etc.) are stripped when they are read.

> You may find it convenient to use the word lists available from Puzzmo’s GitHub repository: `puzzmo-com/words`.

### 2 - Provide game Variables

Board variables must be provided by the user each time they wish to run the program

- `LetterBank.txt`  
  This file provides the letters available for the puzzle and may optionally include a `?` if you wish to use the wildcard.  
  > In a standard Bongo-style setup this is usually 26 tiles (25 used on the board and 1 left over), but the solver also supports a 25–tile bank if you don’t want an extra tile.

  > Note: Utilizing the wildcard (by including a `?` in the letter bank) significantly increases computational complexity. While it is entirely possible that the wildcard may be used in the highest scoring boards, it expands the search-space greatly, making the “climb” to higher scoring boards much slower. 

- `LetterValues.yaml`  
  This file defines the tile values. Use `0` for tiles that are not present in the puzzle, as well as the wildcard (`?`).

- `TableFormat.txt`  
  This file defines the board's multiplier placement and bonus word indexes:
  - `_ [underscore]` is used for basic spaces, not a multiplier and not a bonus word space  
  - `2` indicates a “2× multiplier” space  
  - `3` indicates a “3× multiplier” space  
  - `- [dash]` indicates a bonus word space.  
    - Each row that contains a `-` contributes one letter to the vertical bonus word. In typical puzzles, 4 or 5 rows each contain exactly one `-`, forming a 4- or 5-letter bonus word.

### 3 - Run the program

Run:

```bash
python BongoSolver/BongoSolver.py
```
---
## Core behavior

The solver tries to find 5–word boards that:

- **Fill the 25 board cells** with tiles from the letter bank  
  - For a typical 26–tile bank, that means 25 used and 1 left over.
- **Form a valid vertical bonus word** down the bonus column.
- **Maximize total score**, including:
  - Letter multipliers per cell  
  - Row-level word multipliers (if present)  
  - A common–word bonus (+30% to words in the “common words” list)  
  - The score of the vertical bonus word  

Blank tiles (`?`) can stand in for any letter but always score **0 points**, both in their row and in the bonus word.

> **Note:** At this time, candidate words for rows are sourced entirely from the *common* word list, except when identifying bonus words. This is a heuristic choice to reduce computational complexity and push the search toward more “natural” boards, but it does mean the solver may miss the absolute highest scoring theoretical board.

---

## Search strategy

The solver uses an anytime **backtracking search** with a bunch of pruning and heuristics so it can (optimistically) explore a huge search space without having to enumerate every possible board.

### Candidate generation

- Builds candidate words once from a **common words** list, filtered to those that can be formed from the given letter bank (with `?` wildcards allowed).
- Precomputes a **per–row heuristic score** for each word using the board’s multipliers (ignoring blanks).  
  - This is used for ordering and thresholds.

### Ordering and exploration

- For each word, computes a **potential score** (its best possible row score on the board).
- Globally orders candidate words by this potential, then uses that ordering (with some row-specific filtering) when filling each row.
- This biases the search toward strong words early, which improves the quality of boards found under time limits.

### Row-level pruning

- For each row, the solver computes the **maximum possible row score** across all candidates.
- A configurable `ROW_SCORE_FRACTION` threshold (via `BONGO_ROW_SCORE_FRACTION`) is used to skip placements that score too far below that theoretical max for the row.
- The idea: don’t waste time exploring boards that are clearly never going to hang with the top scores.

### Leaderboard and global pruning

- Maintains a fixed-size **leaderboard** (`TOP_N`) of the best boards seen so far.
- Uses a **state-aware optimistic upper bound** to prune branches:
  - Considers the actual remaining letters (with their values).
  - Considers the remaining board multipliers (future slots).
  - Estimates the best possible future score plus a maxed-out bonus word.
- If even this optimistic bound can’t beat the current worst leaderboard score, the branch gets cut immediately.

---

## Blank-aware scoring

Blanks (`?`) are handled explicitly:

- For each placed word, the solver computes **how many blanks it must use**, and **for which letters**.
- When scoring that row:
  - Blanks are assigned to the **cheapest positions** for that letter (lowest multiplier), which is what an optimal player would do.
  - Those positions score `0`; everything else scores normally according to `letter_values` and the row’s multipliers.
- When building and scoring the **bonus word**, any character that came from a blank tile in its row is also treated as `0` points, even if it forms a high-value letter.

This keeps scoring accurate while still letting blanks add flexibility in hitting multipliers and forming the bonus word.

---

## Anytime behavior

The design is **“anytime”**: you can let it run as long as you want and periodically inspect the leaderboard.

- The search doesn’t need to fully exhaust the space to be useful.
- In practice, you can run it for some fixed duration (e.g., several hours) and use the **best board the solver has discovered so far**.
- Internally it tracks:
  - How many boards were completed  
  - How often the leaderboard improved  
  which makes it easier to tune heuristics.

---

## Configuration and inputs

The solver is configured via environment variables and a `references` directory.

### Environment variables

- `BONGO_BASE_PATH`  
  Base path to the reference files. Defaults to `./references` next to the script.

- `BONGO_ROW_SCORE_FRACTION`  
  Per–row cutoff threshold (`0–1`). Higher values = more aggressive pruning.

- `BONGO_VERBOSE`  
  Enables basic logging when set to a truthy value (e.g. `1`).

### Runtime parameters

- `TOP_N`  
  Leaderboard size, passed to `main(top_n=...)`.

### Reference files

The `references` directory is expected to contain:

- `LetterBank.txt`  
  A single line of characters representing the tile bank for the current puzzle (letters plus optional `?`).

- `LetterValues.yaml`  
  Mapping from letters (and `?`) to integer point values.  
  This supports either:
  - A small YAML-style list format, or  
  - Simple CSV-style lines.

- `TableFormat.txt`  
  Text representation of the board layout. Each line is a row; characters encode:
  - `_` or `-` → letter multiplier `1` (with `-` also marking the bonus column)  
  - `2` → letter multiplier `2`  
  - `3` → letter multiplier `3`  

From this, the solver builds a list of `RowConfig` objects with per-cell multipliers and a `bonus_col_index` for rows that contribute to the vertical bonus word.
