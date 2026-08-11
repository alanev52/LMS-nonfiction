#!/usr/bin/env python3
"""
fix_conllu.py
-------------
Diagnoses and converts pseudo-CoNLL-U files (with non-standard column counts)
into valid 10-column CoNLL-U format.

Expected pseudo format (14 columns, word in column index 3):
    1  _  _  Bönen  _  _  _  _  _  _  _  _  _  _

Output CoNLL-U format (10 columns):
    1  Bönen  _  _  _  _  _  _  _  _

Usage:
    python3 fix_conllu.py --input_dir /path/to/pseudo_conllu \
                         --output_dir /path/to/fixed_conllu \
                         --word_col 3        # 0-indexed column of the word form
                         --dry_run           # optional: only diagnose, don't write
"""

import os
import argparse
from collections import Counter


# ── Configuration ─────────────────────────────────────────────────────────────

COMMENT_PREFIXES = ("#",)       # Lines to pass through unchanged
EXPECTED_COLS    = 10           # Standard CoNLL-U column count
DEFAULT_WORD_COL = 3            # 0-indexed column that holds the word form in pseudo format


# ── Helpers ───────────────────────────────────────────────────────────────────

def is_comment(line: str) -> bool:
    return any(line.startswith(p) for p in COMMENT_PREFIXES)


def diagnose_file(path: str, word_col: int) -> dict:
    """Return a summary of issues found in one file."""
    col_counts   = Counter()
    bad_lines    = []          # (line_no, raw_line, col_count)
    total_tokens = 0

    with open(path, encoding="utf-8") as fh:
        for line_no, raw in enumerate(fh, 1):
            line = raw.rstrip("\n")
            if not line or is_comment(line):
                continue
            cols = line.split("\t")
            n    = len(cols)
            col_counts[n] += 1
            total_tokens  += 1
            if n != EXPECTED_COLS:
                bad_lines.append((line_no, line, n))

    return {
        "total_tokens": total_tokens,
        "col_distribution": dict(col_counts),
        "bad_lines": bad_lines,
        "ok": len(bad_lines) == 0,
    }


def convert_line(line: str, word_col: int) -> str:
    """
    Convert one pseudo-CoNLL-U token line to a valid 10-column line.

    Strategy
    --------
    - Column 0  → ID   (keep as-is)
    - word_col  → FORM (keep as-is)
    - All other columns → _ (underscore)
    """
    cols = line.split("\t")
    token_id = cols[0]
    form     = cols[word_col] if word_col < len(cols) else "_"
    return "\t".join([token_id, form] + ["_"] * 8)


def convert_file(src: str, dst: str, word_col: int) -> int:
    """Write a converted copy of src to dst. Returns number of token lines converted."""
    converted = 0
    os.makedirs(os.path.dirname(dst) if os.path.dirname(dst) else ".", exist_ok=True)

    with open(src, encoding="utf-8") as fh_in, \
         open(dst, "w", encoding="utf-8") as fh_out:

        for raw in fh_in:
            line = raw.rstrip("\n")
            if not line:
                fh_out.write("\n")
                continue
            if is_comment(line):
                fh_out.write(line + "\n")
                continue
            cols = line.split("\t")
            if len(cols) == EXPECTED_COLS:
                # Already correct — pass through unchanged
                fh_out.write(line + "\n")
            else:
                fh_out.write(convert_line(line, word_col) + "\n")
                converted += 1

    return converted


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Diagnose and fix pseudo-CoNLL-U files.")
    parser.add_argument("--input_dir",  required=True, help="Folder containing .txt pseudo-CoNLL-U files")
    parser.add_argument("--output_dir", default=None,  help="Folder for fixed files (default: input_dir/fixed)")
    parser.add_argument("--word_col",   type=int, default=DEFAULT_WORD_COL,
                        help=f"0-indexed column holding the word form (default: {DEFAULT_WORD_COL})")
    parser.add_argument("--ext",        default=".txt", help="File extension to process (default: .txt)")
    parser.add_argument("--dry_run",    action="store_true", help="Diagnose only — do not write any files")
    args = parser.parse_args()

    input_dir  = args.input_dir
    output_dir = args.output_dir or os.path.join(input_dir, "fixed")
    word_col   = args.word_col

    files = sorted(
        f for f in os.listdir(input_dir)
        if f.endswith(args.ext)
    )

    if not files:
        print(f"No *{args.ext} files found in {input_dir}")
        return

    print(f"{'='*60}")
    print(f"  Found {len(files)} file(s) in: {input_dir}")
    print(f"  Word-form column (0-indexed): {word_col}")
    print(f"  Output directory: {output_dir}")
    print(f"  Dry run: {args.dry_run}")
    print(f"{'='*60}\n")

    total_bad_files  = 0
    total_bad_lines  = 0
    total_converted  = 0

    for fname in files:
        src  = os.path.join(input_dir, fname)
        info = diagnose_file(src, word_col)

        status = "OK " if info["ok"] else "FIX"
        print(f"[{status}] {fname}")
        print(f"       tokens: {info['total_tokens']}  |  column distribution: {info['col_distribution']}")

        if not info["ok"]:
            total_bad_files += 1
            bad = info["bad_lines"]
            total_bad_lines += len(bad)
            # Show up to 3 sample bad lines
            for line_no, raw, n in bad[:3]:
                preview = raw[:80] + ("…" if len(raw) > 80 else "")
                print(f"       ⚠  line {line_no}: {n} cols → '{preview}'")
            if len(bad) > 3:
                print(f"       … and {len(bad)-3} more bad line(s)")

            if not args.dry_run:
                dst       = os.path.join(output_dir, fname)
                converted = convert_file(src, dst, word_col)
                total_converted += converted
                print(f"       ✓  written → {dst}  ({converted} lines converted)")

        print()

    # ── Summary ──────────────────────────────────────────────────────────────
    print(f"{'='*60}")
    print(f"  Summary")
    print(f"  Files checked  : {len(files)}")
    print(f"  Files with issues: {total_bad_files}")
    print(f"  Bad token lines  : {total_bad_lines}")
    if not args.dry_run:
        print(f"  Lines converted  : {total_converted}")
        print(f"  Output dir       : {output_dir}")
    else:
        print(f"  (Dry run — no files written)")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
