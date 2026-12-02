"""
utils.py - Shared helpers: safe CSV loading, missing-value detection,
date parsing/format detection and phone normalisation.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from config import DATE_FORMATS, EXPECTED_COLUMNS, NULL_TOKENS

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------
class PipelineError(Exception):
    """Base class for errors the pipeline knows how to report."""


class SchemaError(PipelineError):
    """The input file does not have the expected columns."""


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------
def load_raw(path: str | Path) -> pd.DataFrame:
    """Load the CSV with every value as a string so nothing is silently coerced.

    Raw-as-text matters for data quality work: if pandas converted '2024-02-30'
    to NaT or '000-000-0000000' to a float, we would lose the evidence of what
    was actually wrong.
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Input file not found: {path}")
    try:
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
    except (pd.errors.ParserError, UnicodeDecodeError) as exc:
        raise PipelineError(f"Could not parse CSV {path}: {exc}") from exc

    if df.empty:
        raise PipelineError(f"Input file {path} contains no data rows")

    missing = [c for c in EXPECTED_COLUMNS if c not in df.columns]
    if missing:
        raise SchemaError(f"Missing expected columns: {missing}")
    extra = [c for c in df.columns if c not in EXPECTED_COLUMNS]
    if extra:
        log.warning("Ignoring unexpected columns: %s", extra)

    return df[EXPECTED_COLUMNS].reset_index(drop=True)


def line_no(idx: int) -> int:
    """DataFrame index -> line number in the CSV file (header is line 1)."""
    return int(idx) + 2


# ---------------------------------------------------------------------------
# Missing values
# ---------------------------------------------------------------------------
def is_missing(value) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and pd.isna(value):
        return True
    return str(value).strip().lower() in NULL_TOKENS


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------
_DATE_SHAPES = [
    (re.compile(r"^\d{4}-\d{2}-\d{2}$"), "YYYY-MM-DD"),
    (re.compile(r"^\d{2}-\d{2}-\d{4}$"), "DD-MM-YYYY"),
    (re.compile(r"^\d{1,2}/\d{1,2}/\d{4}$"), "NN/NN/YYYY (slash)"),
    (re.compile(r"^[A-Za-z]+ \d{1,2}, \d{4}$"), "Month D, YYYY"),
]


def detect_date_format(value: str) -> str:
    """Describe the *shape* of a date string (not whether it is a real date)."""
    if is_missing(value):
        return "missing"
    v = str(value).strip()
    for pattern, label in _DATE_SHAPES:
        if pattern.match(v):
            return label
    return "unrecognised text"


def parse_date(value: str) -> tuple[date | None, str]:
    """Try every known format. Returns (date, format_label) or (None, reason)."""
    if is_missing(value):
        return None, "missing"
    v = str(value).strip()
    for fmt, label in DATE_FORMATS:
        try:
            return datetime.strptime(v, fmt).date(), label
        except ValueError:
            continue
    if detect_date_format(v) != "unrecognised text":
        return None, "impossible calendar date"
    return None, "unparseable text"


def age_on(dob: date, ref: date) -> int:
    return ref.year - dob.year - ((ref.month, ref.day) < (dob.month, dob.day))


# ---------------------------------------------------------------------------
# Phones
# ---------------------------------------------------------------------------
_PHONE_SHAPES = [
    (re.compile(r"^\d{3}-\d{3}-\d{4}$"), "XXX-XXX-XXXX (standard)"),
    (re.compile(r"^\d{3}\.\d{3}\.\d{4}$"), "XXX.XXX.XXXX (dots)"),
    (re.compile(r"^\(\d{3}\) \d{3}-\d{4}$"), "(XXX) XXX-XXXX (parentheses)"),
    (re.compile(r"^\+1-\d{3}-\d{3}-\d{4}$"), "+1-XXX-XXX-XXXX (country code)"),
]


def detect_phone_format(value: str) -> str:
    if is_missing(value):
        return "missing"
    v = str(value).strip()
    if re.search(r"[A-Za-z]", v):
        return "contains letters"
    for pattern, label in _PHONE_SHAPES:
        if pattern.match(v):
            return label
    n_digits = len(re.sub(r"\D", "", v))
    return f"non-standard ({n_digits} digits)"


def normalize_phone(value: str) -> tuple[str | None, str]:
    """Return (XXX-XXX-XXXX, 'ok') or (None, reason).

    Accepts any punctuation and a leading US country code '1'. Rejects letters,
    wrong digit counts and numbers that cannot exist under the North American
    Numbering Plan (area code or exchange starting with 0 or 1).
    """
    if is_missing(value):
        return None, "missing"
    v = str(value).strip()
    if re.search(r"[A-Za-z]", v):
        return None, "contains letters"
    digits = re.sub(r"\D", "", v)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        return None, f"wrong digit count ({len(digits)})"
    if digits[0] in "01" or digits[3] in "01":
        return None, "not a valid North American number"
    return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}", "ok"


# ---------------------------------------------------------------------------
# Report formatting helpers
# ---------------------------------------------------------------------------
def standalone_args(default_input: str, default_output: str = "output"):
    """CLI for running one part on its own: [input] [output_dir] [--ref-date YYYY-MM-DD]."""
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("input", nargs="?", default=default_input)
    ap.add_argument("output_dir", nargs="?", default=default_output)
    ap.add_argument("--ref-date", type=date.fromisoformat, default=None,
                    help="date used for age / future-date checks (default: today)")
    a = ap.parse_args()
    return a.input, a.output_dir, a.ref_date


def banner(title: str, char: str = "=", width: int = 78) -> str:
    return f"{char * width}\n{title}\n{char * width}"


def section(title: str, width: int = 78) -> str:
    return f"\n{title}\n{'-' * min(len(title), width)}"


def pct(n: int, total: int) -> str:
    return f"{(100.0 * n / total) if total else 0:.1f}%"


def write_text(path: str | Path, text: str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.rstrip() + "\n", encoding="utf-8")
    return path
