"""
cleaning.py - Part 4: Clean the data.

Normalisation
  phone  -> XXX-XXX-XXXX          dates -> YYYY-MM-DD
  names  -> Title Case            status -> trimmed, lower-case
  all text trimmed; null tokens ('N/A', ...) -> empty

Missing / invalid value strategy  ("fix if certain, otherwise blank + flag")
  * FIX       when the correct value can be derived with certainty
              (format conversions, trimming, casing).
  * RECOVER   corrupted names from the email address (first.last@...), but only
              when the *other* name on the row matches the email, which proves
              the email belongs to this person.
  * REASSIGN  colliding customer_ids: the first occurrence keeps the ID; later
              ones get the number embedded in their email if it is free,
              otherwise max(id)+1.
  * BLANK + FLAG anything that cannot be fixed with certainty (invalid email,
              junk phone, impossible / future dates, negative or > $10M income,
              unknown status, placeholder address). The value is set to empty and
              a reason is added to a new `dq_flags` column. We never invent data.
  * DELETE    only exact duplicate rows (none found in this file). Rows with bad
              fields are kept: the rest of the record is still valuable and
              deleting would hide the problem from the people who must fix it.

Run standalone:  python cleaning.py [input_csv] [output_dir]
"""
from __future__ import annotations

import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from io import StringIO
from pathlib import Path

import pandas as pd

from config import (ADDRESS_MAX_LEN, ADDRESS_MIN_LEN, EMAIL_NAME_RE, EMAIL_RE,
                    EXPECTED_COLUMNS, INCOME_MAX, INCOME_MIN, MAX_AGE_YEARS,
                    NAME_MAX_LEN, NAME_MIN_LEN, NAME_RE, PLACEHOLDER_ADDRESSES,
                    VALID_STATUSES)
from utils import (age_on, banner, is_missing, line_no, load_raw, normalize_phone,
                   parse_date, pct, section, standalone_args, write_text)

NULLABLE_AFTER_CLEANING = {"first_name", "last_name", "email", "phone", "date_of_birth",
                           "address", "income", "account_status", "created_date"}


@dataclass
class Change:
    line: int
    customer_id: str
    column: str
    action: str       # TRIMMED | NORMALIZED | RECOVERED | REASSIGNED | BLANKED+FLAGGED | FLAGGED | DROPPED
    old: str
    new: str
    reason: str


def _valid_name(s: str) -> bool:
    return bool(s) and NAME_MIN_LEN <= len(s) <= NAME_MAX_LEN and bool(NAME_RE.match(s))


def smart_title(s: str) -> str:
    """Title-case names that are ALL CAPS or all lower; leave mixed case alone so
    'McDonald' or 'DeAngelo' are not damaged."""
    if s.isupper() or s.islower():
        return s.title()          # "o'brien" -> "O'Brien", "mary-jane" -> "Mary-Jane"
    return s[0].upper() + s[1:]


def clean(raw: pd.DataFrame, ref_date: date | None = None):
    ref_date = ref_date or date.today()
    df = raw.copy()
    log: list[Change] = []
    flags: dict[int, list[str]] = defaultdict(list)
    orig_id = {i: str(v).strip() for i, v in raw["customer_id"].items()}

    def rec(i, col, action, old, new, reason, flag=None):
        log.append(Change(line_no(i), orig_id[i], col, action, str(old), str(new), reason))
        if flag:
            flags[i].append(flag)

    # 0. Exact duplicate rows ------------------------------------------------
    dups = df.index[df.duplicated(keep="first")]
    for i in dups:
        rec(i, "*", "DROPPED", "entire row", "", "exact duplicate of an earlier row")
    df = df.drop(index=dups)

    # 1. Trim whitespace + convert null tokens --------------------------------
    for col in EXPECTED_COLUMNS:
        for i, v in df[col].items():
            s = str(v)
            if is_missing(s):
                if s != "":
                    rec(i, col, "NORMALIZED", s, "", "null token converted to empty")
                df.at[i, col] = ""
            elif s != s.strip():
                rec(i, col, "TRIMMED", repr(s), repr(s.strip()), "leading/trailing whitespace removed")
                df.at[i, col] = s.strip()

    # 2. customer_id collisions ------------------------------------------------
    used = {int(v) for v in df["customer_id"] if v.isdigit()}
    seen = set()
    for i, v in df["customer_id"].items():
        if v in seen:
            m = re.search(r"(\d+)@", df.at[i, "email"])
            cand = int(m.group(1)) if m else None
            new = cand if cand and cand not in used else max(used) + 1
            how = "number embedded in email" if new == cand else "next free ID"
            used.add(new)
            df.at[i, "customer_id"] = str(new)
            rec(i, "customer_id", "REASSIGNED", v, new,
                f"duplicate ID; reassigned using {how}", "customer_id_reassigned")
        seen.add(df.at[i, "customer_id"])

    # 3. Names ------------------------------------------------------------------
    for i in df.index:
        fn, ln = df.at[i, "first_name"], df.at[i, "last_name"]
        em = df.at[i, "email"].lower()
        m = EMAIL_NAME_RE.match(em) if EMAIL_RE.match(em) else None
        ef, el = (m.group(1), m.group(2)) if m else (None, None)
        fn_ok, ln_ok = _valid_name(fn), _valid_name(ln)

        for col, val, ok, other_ok, other_val, email_part, other_email_part in (
            ("first_name", fn, fn_ok, ln_ok, ln, ef, el),
            ("last_name", ln, ln_ok, fn_ok, fn, el, ef),
        ):
            if ok:
                new = smart_title(val)
                if new != val:
                    rec(i, col, "NORMALIZED", val, new, "converted to Title Case")
                    df.at[i, col] = new
                continue
            problem = "missing" if val == "" else (
                f"length {len(val)}" if not NAME_MIN_LEN <= len(val) <= NAME_MAX_LEN
                else "non-alphabetic characters")
            if email_part and other_ok and other_val.lower() == other_email_part:
                new = email_part.title()
                df.at[i, col] = new
                rec(i, col, "RECOVERED", val[:30], new,
                    f"{problem}; recovered from email (other name matches email)",
                    f"{col}_recovered_from_email")
            else:
                df.at[i, col] = ""
                rec(i, col, "BLANKED+FLAGGED", val[:30], "", f"{problem}; not recoverable",
                    f"{col}_invalid")

    # 4. Email -----------------------------------------------------------------
    for i, v in df["email"].items():
        if v == "":
            flags[i].append("email_missing")
            continue
        low = v.lower()
        if EMAIL_RE.match(low):
            if low != v:
                rec(i, "email", "NORMALIZED", v, low, "lower-cased")
                df.at[i, "email"] = low
        else:
            df.at[i, "email"] = ""
            rec(i, "email", "BLANKED+FLAGGED", v, "", "invalid email format", "email_invalid")

    # 5. Phone -----------------------------------------------------------------
    for i, v in df["phone"].items():
        if v == "":
            flags[i].append("phone_missing")
            continue
        norm, reason = normalize_phone(v)
        if norm is None:
            df.at[i, "phone"] = ""
            rec(i, "phone", "BLANKED+FLAGGED", v, "", reason, "phone_invalid")
        elif norm != v:
            df.at[i, "phone"] = norm
            rec(i, "phone", "NORMALIZED", v, norm, "reformatted to XXX-XXX-XXXX")

    # 6/7. Dates -----------------------------------------------------------------
    parsed: dict[str, dict[int, date | None]] = {"date_of_birth": {}, "created_date": {}}
    for col, tag in (("date_of_birth", "dob"), ("created_date", "created_date")):
        for i, v in df[col].items():
            if v == "":
                flags[i].append(f"{tag}_missing")
                parsed[col][i] = None
                continue
            d, fmt = parse_date(v)
            problem = None
            if d is None:
                problem, f = f"invalid date ({fmt})", f"{tag}_invalid"
            elif d > ref_date:
                problem, f = "date in the future", f"{tag}_future"
            elif col == "date_of_birth" and age_on(d, ref_date) > MAX_AGE_YEARS:
                problem, f = f"implies age {age_on(d, ref_date)} > {MAX_AGE_YEARS}", f"{tag}_implausible_age"
            if problem:
                df.at[i, col] = ""
                parsed[col][i] = None
                rec(i, col, "BLANKED+FLAGGED", v, "", problem, f)
            else:
                parsed[col][i] = d
                iso = d.isoformat()
                if iso != v:
                    df.at[i, col] = iso
                    note = " (assumed US MM/DD/YYYY)" if fmt == "MM/DD/YYYY" else ""
                    rec(i, col, "NORMALIZED", v, iso, f"converted from {fmt}{note}")

    for i in df.index:
        dob, cre = parsed["date_of_birth"][i], parsed["created_date"][i]
        if dob and cre and cre < dob:
            rec(i, "created_date", "FLAGGED", cre, cre, "created before date of birth",
                "created_before_dob")

    # 8. Address -----------------------------------------------------------------
    for i, v in df["address"].items():
        if v == "":
            flags[i].append("address_missing")
        elif v.lower() in PLACEHOLDER_ADDRESSES or not ADDRESS_MIN_LEN <= len(v) <= ADDRESS_MAX_LEN:
            df.at[i, "address"] = ""
            rec(i, "address", "BLANKED+FLAGGED", v, "", "placeholder / too short", "address_invalid")

    # 9. Income -------------------------------------------------------------------
    for i, v in df["income"].items():
        if v == "":
            flags[i].append("income_missing")
            continue
        try:
            x = float(v)
        except ValueError:
            df.at[i, "income"] = ""
            rec(i, "income", "BLANKED+FLAGGED", v, "", "not numeric", "income_invalid")
            continue
        if x < INCOME_MIN:
            df.at[i, "income"] = ""
            rec(i, "income", "BLANKED+FLAGGED", v, "", "negative income", "income_negative")
        elif x > INCOME_MAX:
            df.at[i, "income"] = ""
            rec(i, "income", "BLANKED+FLAGGED", v, "",
                f"exceeds ${INCOME_MAX:,} (possible cents/dollars unit error)", "income_out_of_range")
        else:
            df.at[i, "income"] = f"{x:.2f}"   # consistent 2-dp formatting (not logged)

    # 10. Account status ---------------------------------------------------------
    for i, v in df["account_status"].items():
        low = v.lower()
        if low in VALID_STATUSES:
            if low != v:
                rec(i, "account_status", "NORMALIZED", v, low, "lower-cased")
                df.at[i, "account_status"] = low
        else:
            df.at[i, "account_status"] = ""
            rec(i, "account_status", "BLANKED+FLAGGED", v, "",
                "not an allowed value - needs business decision", "status_needs_review")

    # Flags column ----------------------------------------------------------------
    df["dq_flags"] = [";".join(flags.get(i, [])) for i in df.index]
    df["customer_id"] = df["customer_id"].astype(int)
    df = df.reset_index(drop=True)
    return df, log


def unflagged_nulls(df: pd.DataFrame) -> list[tuple[int, str]]:
    """Every blank value in the cleaned file must be explained by a dq_flag."""
    prefix = {"date_of_birth": "dob", "account_status": "status"}
    out = []
    for i, row in df.iterrows():
        for col in NULLABLE_AFTER_CLEANING:
            if row[col] == "" and prefix.get(col, col) not in row["dq_flags"]:
                out.append((row["customer_id"], col))
    return out


def render_log(raw_df, clean_df, log, pre_res, post_res, uncovered) -> str:
    from validator import rule_table, summarize
    out = StringIO()
    w = lambda s="": out.write(s + "\n")  # noqa: E731
    n = len(clean_df)

    w(banner("CLEANING LOG  -  Part 4: Clean the Data"))
    w(f"Input rows  : {len(raw_df)}")
    w(f"Output rows : {n}  (rows dropped: {len(raw_df) - n})")
    w(f"Changes     : {len(log)} logged changes")
    w("Output file : customers_cleaned.csv (original 10 columns + dq_flags)")

    w(section("STRATEGY"))
    w(__doc__.split("Missing / invalid value strategy")[1].split("Run standalone")[0].rstrip())
    w("\n  Normalisation rules: phone -> XXX-XXX-XXXX; dates -> YYYY-MM-DD; names -> Title")
    w("  Case (ALL-CAPS / lower-case only, so mixed case like 'McDonald' is preserved);")
    w("  email -> lower case; status -> lower case; income -> 2 decimal places.")

    w(section("SUMMARY OF CHANGES BY ACTION"))
    for a, c in Counter(ch.action for ch in log).most_common():
        w(f"  {a:<17}{c:>4}")
    w(section("SUMMARY OF CHANGES BY COLUMN"))
    by = defaultdict(Counter)
    for ch in log:
        by[ch.column][ch.action] += 1
    for col in ["*"] + EXPECTED_COLUMNS:
        if by[col]:
            w(f"  {col:<16}" + ", ".join(f"{a} {c}" for a, c in by[col].most_common()))

    w(section("POST-VALIDATION  (validators re-run on the cleaned data)"))
    w("  BEFORE cleaning:")
    w(summarize(pre_res).rstrip())
    w("\n  AFTER cleaning (blank values allowed only where the strategy blanked + flagged them):")
    w(summarize(post_res).rstrip())
    w(f"\n  Blank values not explained by a dq_flag: {len(uncovered)}"
      + ("  -> OK" if not uncovered else f"  -> PROBLEM: {uncovered}"))
    w(f"  Errors: {len(pre_res.errors)} -> {len(post_res.errors)}   "
      f"Warnings: {len(pre_res.warnings)} -> {len(post_res.warnings)}")
    w("\n  Rule-by-rule after cleaning:")
    w(rule_table(post_res).rstrip())

    flagged = clean_df[clean_df["dq_flags"] != ""]
    w(section(f"RECORDS FLAGGED FOR REVIEW  ({len(flagged)} of {n}, {pct(len(flagged), n)})"))
    flag_counts = Counter(f for fs in flagged["dq_flags"] for f in fs.split(";"))
    for f, c in flag_counts.most_common():
        w(f"  {c:>4}  {f}")
    w("")
    for _, r in flagged.iterrows():
        w(f"  id {r['customer_id']:>4}: {r['dq_flags']}")

    w(section("DETAILED CHANGE LOG"))
    w(f"  {'line':>4} {'orig_id':>7}  {'column':<15}{'action':<17}{'old -> new':<48} reason")
    for ch in log:
        old = ch.old if len(ch.old) <= 22 else ch.old[:19] + "..."
        new = ch.new if ch.new != "" else "(blank)"
        w(f"  {ch.line:>4} {ch.customer_id:>7}  {ch.column:<15}{ch.action:<17}"
          f"{(old + ' -> ' + new):<48} {ch.reason}")
    return out.getvalue()


def run(input_csv, output_dir, raw_df=None, ref_date=None):
    from validator import validate
    raw_df = load_raw(input_csv) if raw_df is None else raw_df
    pre = validate(raw_df, label="raw", ref_date=ref_date)
    cleaned, log = clean(raw_df, ref_date)
    post = validate(cleaned[EXPECTED_COLUMNS].astype(str), label="cleaned",
                    nullable=NULLABLE_AFTER_CLEANING, ref_date=ref_date)
    uncovered = unflagged_nulls(cleaned)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    cleaned.to_csv(out / "customers_cleaned.csv", index=False)
    write_text(out / "cleaning_log.txt", render_log(raw_df, cleaned, log, pre, post, uncovered))
    return cleaned, log, pre, post, uncovered


if __name__ == "__main__":
    src, dst, ref = standalone_args("data/customers_raw.csv")
    c, lg, pre, post, unc = run(src, dst, ref_date=ref)
    print(f"customers_cleaned.csv + cleaning_log.txt written to {dst}/ - {len(lg)} changes; "
          f"errors {len(pre.errors)} -> {len(post.errors)}")
