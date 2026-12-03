"""
validator.py - Part 3: A custom, rule-based data validator.

Why custom instead of Pandera / Great Expectations?
  * zero extra dependencies - runs anywhere pandas runs;
  * every rule is a small, readable function tied to the brief's rule table;
  * it reports the exact CSV line, customer_id, column, rule and offending value,
    which is what a data steward needs to fix things;
  * the same rule set validates both the raw file and the cleaned file. When
    validating cleaned data, columns where the cleaning strategy deliberately
    set a value to null (and flagged it) can be declared `nullable`.

Rules work on string values, so they behave identically on raw text and on the
cleaned CSV.

Run standalone:  python validator.py [input_csv] [output_dir]
"""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from io import StringIO
from pathlib import Path
from typing import Callable, Optional

import pandas as pd

from config import (ADDRESS_MAX_LEN, ADDRESS_MIN_LEN, EMAIL_RE, EXPECTED_COLUMNS,
                    INCOME_MAX, INCOME_MIN, INTEGER_RE, ISO_DATE_RE, MAX_AGE_YEARS,
                    NAME_MAX_LEN, NAME_MIN_LEN, NAME_RE, PHONE_STANDARD_RE,
                    PLACEHOLDER_ADDRESSES, VALID_STATUSES)
from utils import (age_on, banner, is_missing, line_no, load_raw, normalize_phone,
                   parse_date, pct, section, standalone_args, write_text)

ERROR, WARNING = "ERROR", "WARNING"


# ---------------------------------------------------------------------------
# Rule model
# ---------------------------------------------------------------------------
@dataclass
class Rule:
    column: str
    name: str
    description: str
    check: Callable[[str], Optional[str]]   # returns an error message, or None if OK
    severity: str = ERROR


@dataclass
class Failure:
    line: int
    customer_id: str
    column: str
    rule: str
    severity: str
    value: str
    message: str


@dataclass
class ValidationResult:
    label: str
    n_rows: int
    rules: list[Rule]
    failures: list[Failure] = field(default_factory=list)
    nullable_skipped: Counter = field(default_factory=Counter)
    checks_run: int = 0

    @property
    def errors(self):
        return [f for f in self.failures if f.severity == ERROR]

    @property
    def warnings(self):
        return [f for f in self.failures if f.severity == WARNING]

    @property
    def rows_with_errors(self) -> set[int]:
        return {f.line for f in self.errors}

    @property
    def passed(self) -> bool:
        return not self.errors


# ---------------------------------------------------------------------------
# Individual checks (each returns None when the value is valid)
# ---------------------------------------------------------------------------
def _positive_int(v):
    s = v.strip()
    if s != v:
        return "has surrounding whitespace"
    if not INTEGER_RE.match(s) or int(s) <= 0:
        return "not a positive integer"
    return None


def _name_length(v):
    return None if NAME_MIN_LEN <= len(v) <= NAME_MAX_LEN else \
        f"length {len(v)} outside {NAME_MIN_LEN}-{NAME_MAX_LEN}"


def _name_alpha(v):
    if v != v.strip():
        return "has leading/trailing whitespace"
    return None if NAME_RE.match(v) else "contains non-alphabetic characters"


def _email(v):
    return None if EMAIL_RE.match(v) else "invalid email format"


def _phone_valid(v):
    norm, reason = normalize_phone(v)
    return None if norm else f"not a usable phone number ({reason})"


def _phone_format(v):
    return None if PHONE_STANDARD_RE.match(v) else "not in XXX-XXX-XXXX format"


def _iso_format(v):
    return None if ISO_DATE_RE.match(v) else "not in YYYY-MM-DD format"


def _real_date(v):
    d, reason = parse_date(v)
    return None if d else f"not a valid date ({reason})"


def _make_not_future(ref: date):
    def check(v):
        d, _ = parse_date(v)
        return f"date is in the future (after {ref})" if d and d > ref else None
    return check


def _make_max_age(ref: date):
    def check(v):
        d, _ = parse_date(v)
        if d and d <= ref and age_on(d, ref) > MAX_AGE_YEARS:
            return f"implies age {age_on(d, ref)} (> {MAX_AGE_YEARS})"
        return None
    return check


def _address_length(v):
    return None if ADDRESS_MIN_LEN <= len(v.strip()) <= ADDRESS_MAX_LEN else \
        f"length {len(v.strip())} outside {ADDRESS_MIN_LEN}-{ADDRESS_MAX_LEN}"


def _address_placeholder(v):
    return "placeholder value" if v.strip().lower() in PLACEHOLDER_ADDRESSES else None


def _numeric(v):
    try:
        float(v)
        return None
    except ValueError:
        return "not numeric"


def _income_range(v):
    try:
        x = float(v)
    except ValueError:
        return None  # reported by _numeric
    if x < INCOME_MIN:
        return "negative income"
    if x > INCOME_MAX:
        return f"exceeds ${INCOME_MAX:,}"
    return None


def _status(v):
    return None if v in VALID_STATUSES else f"not one of {sorted(VALID_STATUSES)}"


def build_rules(ref_date: date) -> list[Rule]:
    nf, ma = _make_not_future(ref_date), _make_max_age(ref_date)
    return [
        Rule("customer_id", "positive_integer", "Integer > 0", _positive_int),
        Rule("first_name", "length_2_50", "2-50 characters", _name_length),
        Rule("first_name", "alphabetic", "Letters only (' - and space allowed between letters)", _name_alpha),
        Rule("last_name", "length_2_50", "2-50 characters", _name_length),
        Rule("last_name", "alphabetic", "Letters only (' - and space allowed between letters)", _name_alpha),
        Rule("email", "email_format", "local@domain.tld", _email),
        Rule("phone", "phone_valid", "Can be normalised to a 10-digit NANP number", _phone_valid),
        Rule("phone", "phone_format", "Stored as XXX-XXX-XXXX", _phone_format, WARNING),
        Rule("date_of_birth", "iso_format", "Stored as YYYY-MM-DD", _iso_format),
        Rule("date_of_birth", "valid_date", "A real calendar date", _real_date),
        Rule("date_of_birth", "not_future", "Not after the run date", nf),
        Rule("date_of_birth", "age_max_150", f"Age <= {MAX_AGE_YEARS}", ma),
        Rule("address", "length_10_200", "10-200 characters", _address_length),
        Rule("address", "not_placeholder", "Not a placeholder such as '1 A St'", _address_placeholder),
        Rule("income", "numeric", "Parses as a number", _numeric),
        Rule("income", "range_0_10M", f"{INCOME_MIN} <= income <= {INCOME_MAX:,}", _income_range),
        Rule("account_status", "allowed_value", "active / inactive / suspended", _status),
        Rule("created_date", "iso_format", "Stored as YYYY-MM-DD", _iso_format),
        Rule("created_date", "valid_date", "A real calendar date", _real_date),
        Rule("created_date", "not_future", "Not after the run date", nf),
    ]


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------
def validate(df: pd.DataFrame, label: str = "dataset", nullable: set[str] | None = None,
             ref_date: date | None = None) -> ValidationResult:
    """Apply every rule to every row; then dataset-level and cross-field rules.

    nullable: columns where an empty value is acceptable (used for the cleaned
    file, where the cleaning strategy deliberately blanks unfixable values and
    records why in the dq_flags column).
    """
    ref_date = ref_date or date.today()
    nullable = nullable or set()
    rules = build_rules(ref_date)
    res = ValidationResult(label=label, n_rows=len(df), rules=rules)

    missing_cols = [c for c in EXPECTED_COLUMNS if c not in df.columns]
    if missing_cols:
        for c in missing_cols:
            res.failures.append(Failure(1, "-", c, "schema", ERROR, "", "column missing"))
        return res

    by_col = defaultdict(list)
    for r in rules:
        by_col[r.column].append(r)

    for idx, row in df.iterrows():
        cid = str(row["customer_id"]).strip()
        for col in EXPECTED_COLUMNS:
            raw = row[col]
            val = "" if raw is None or (isinstance(raw, float) and pd.isna(raw)) else str(raw)
            res.checks_run += 1
            if is_missing(val):
                if col in nullable:
                    res.nullable_skipped[col] += 1
                else:
                    res.failures.append(Failure(line_no(idx), cid, col, "not_null", ERROR,
                                                val, "required value is missing"))
                continue
            for rule in by_col[col]:
                res.checks_run += 1
                msg = rule.check(val)
                if msg:
                    res.failures.append(Failure(line_no(idx), cid, col, rule.name,
                                                rule.severity, val, msg))

    # Dataset-level: uniqueness of customer_id
    ids = df["customer_id"].astype(str).str.strip()
    dup_mask = ids.duplicated(keep="first")
    res.checks_run += 1
    for idx in df.index[dup_mask]:
        first = df.index[(ids == ids[idx])][0]
        res.failures.append(Failure(line_no(idx), ids[idx], "customer_id", "unique", ERROR,
                                    ids[idx], f"duplicate of line {line_no(first)}"))

    # Cross-field: account can't be created before the customer was born
    for idx, row in df.iterrows():
        dob, _ = parse_date(row["date_of_birth"]) if not is_missing(row["date_of_birth"]) else (None, "")
        cre, _ = parse_date(row["created_date"]) if not is_missing(row["created_date"]) else (None, "")
        res.checks_run += 1
        if dob and cre and cre < dob:
            res.failures.append(Failure(line_no(idx), str(row["customer_id"]).strip(), "created_date",
                                        "created_after_dob", ERROR, str(row["created_date"]),
                                        f"account created before date of birth ({row['date_of_birth']})"))
    return res


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------
def summarize(res: ValidationResult) -> str:
    out = StringIO()
    w = lambda s="": out.write(s + "\n")  # noqa: E731
    n = res.n_rows
    bad_rows = len(res.rows_with_errors)
    w(f"  Dataset            : {res.label}")
    w(f"  Rows validated     : {n}")
    w(f"  Checks executed    : {res.checks_run:,}")
    w(f"  Errors / warnings  : {len(res.errors)} / {len(res.warnings)}")
    w(f"  Rows passing       : {n - bad_rows} ({pct(n - bad_rows, n)})")
    w(f"  Rows with errors   : {bad_rows} ({pct(bad_rows, n)})")
    w(f"  RESULT             : {'PASS' if res.passed else 'FAIL'}")
    if res.nullable_skipped:
        w("  Deliberate nulls (allowed, flagged in dq_flags): "
          + ", ".join(f"{c}={k}" for c, k in sorted(res.nullable_skipped.items())))
    return out.getvalue()


def rule_table(res: ValidationResult) -> str:
    counts = Counter((f.column, f.rule) for f in res.failures)
    out = StringIO()
    w = lambda s="": out.write(s + "\n")  # noqa: E731
    w(f"  {'column':<16}{'rule':<20}{'severity':<10}{'failures':>9}   description")
    rows = [(r.column, r.name, r.severity, r.description) for r in res.rules]
    rows += [(c, "not_null", ERROR, "Required value present") for c in EXPECTED_COLUMNS]
    rows += [("customer_id", "unique", ERROR, "No duplicate IDs"),
             ("created_date", "created_after_dob", ERROR, "created_date >= date_of_birth")]
    order = {c: i for i, c in enumerate(EXPECTED_COLUMNS)}
    for col, name, sev, desc in sorted(rows, key=lambda r: (order[r[0]], r[1] != "not_null")):
        c = counts.get((col, name), 0)
        mark = "" if c == 0 else "  <--"
        w(f"  {col:<16}{name:<20}{sev:<10}{c:>9}   {desc}{mark}")
    return out.getvalue()


def render_report(res: ValidationResult) -> str:
    out = StringIO()
    w = lambda s="": out.write(s + "\n")  # noqa: E731
    w(banner("VALIDATION RESULTS  -  Part 3: Data Validator"))
    w("Tool: custom rule engine (validator.py). Every rule from the brief's rule table")
    w("is implemented as a separate, named check so failures can be traced precisely.")
    w("Severity: ERROR = breaks a schema rule; WARNING = valid data, wrong formatting.")
    w(section("SUMMARY"))
    w(summarize(res).rstrip())
    w(section("FAILURES BY RULE"))
    w(rule_table(res).rstrip())

    w(section("FAILURES BY COLUMN"))
    col_counts = Counter(f.column for f in res.failures)
    for col in EXPECTED_COLUMNS:
        rows = len({f.line for f in res.failures if f.column == col})
        w(f"  {col:<16}{col_counts.get(col, 0):>4} failures in {rows:>3} rows")

    w(section("DETAILED FAILURES  (grouped by CSV line)"))
    by_line = defaultdict(list)
    for f in res.failures:
        by_line[f.line].append(f)
    if not by_line:
        w("  None - every row passed every rule.")
    for line in sorted(by_line):
        fs = by_line[line]
        w(f"  line {line:>3}  (customer_id {fs[0].customer_id})")
        for f in fs:
            v = f.value if len(f.value) <= 40 else f.value[:37] + "..."
            w(f"      [{f.severity:<7}] {f.column:<15} {f.rule:<18} value='{v}'  -> {f.message}")
    return out.getvalue()


def run(input_csv: str | Path, output_dir: str | Path, df: pd.DataFrame | None = None,
        ref_date: date | None = None) -> ValidationResult:
    df = load_raw(input_csv) if df is None else df
    res = validate(df, label=f"{Path(input_csv).name} (raw)", ref_date=ref_date)
    write_text(Path(output_dir) / "validation_results.txt", render_report(res))
    return res


if __name__ == "__main__":
    src, dst, ref = standalone_args("data/customers_raw.csv")
    r = run(src, dst, ref_date=ref)
    print(f"validation_results.txt written to {dst}/ - {len(r.errors)} errors, "
          f"{len(r.warnings)} warnings, {len(r.rows_with_errors)} rows failing")
