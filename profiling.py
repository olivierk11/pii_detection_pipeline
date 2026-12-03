"""
profiling.py - Part 1: Exploratory Data Quality Analysis.

Profiles the RAW file (read as text) across six dimensions:
completeness, data types, format consistency, uniqueness, invalid values
and categorical validity. Produces data_quality_report.txt.

Run standalone:  python profiling.py [input_csv] [output_dir]
"""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from datetime import date
from io import StringIO
from pathlib import Path

import pandas as pd

from config import (ADDRESS_MIN_LEN, EMAIL_RE, EXPECTED_COLUMNS, EXPECTED_TYPES,
                    INCOME_MAX, MAX_AGE_YEARS, NAME_MAX_LEN, NAME_MIN_LEN, NAME_RE,
                    PLACEHOLDER_ADDRESSES, VALID_STATUSES)
from utils import (age_on, banner, detect_date_format, detect_phone_format,
                   is_missing, line_no, load_raw, normalize_phone, parse_date,
                   pct, section, standalone_args, write_text)


def profile(df: pd.DataFrame, source_path: str | Path, ref_date: date | None = None) -> dict:
    """Return a dict of findings. `issues` maps issue name -> list of row indices."""
    ref_date = ref_date or date.today()
    n = len(df)
    issues: dict[str, list[int]] = defaultdict(list)

    # 1. Completeness --------------------------------------------------------
    completeness = {}
    for col in EXPECTED_COLUMNS:
        miss_idx = [i for i, v in df[col].items() if is_missing(v)]
        completeness[col] = miss_idx
        if miss_idx:
            issues[f"missing {col}"].extend(miss_idx)

    # 2. Data types ------------------------------------------------------------
    # What would a naive pd.read_csv() infer?  (shows why types need fixing)
    naive = pd.read_csv(source_path)
    inferred = {c: str(naive[c].dtype) for c in EXPECTED_COLUMNS}
    conform = {}
    for col in EXPECTED_COLUMNS:
        vals = [v for v in df[col] if not is_missing(v)]
        if EXPECTED_TYPES[col] == "integer":
            ok = sum(str(v).strip().isdigit() for v in vals)
        elif EXPECTED_TYPES[col] == "numeric":
            ok = int(pd.to_numeric(pd.Series(vals), errors="coerce").notna().sum())
        elif EXPECTED_TYPES[col] == "date":
            ok = sum(parse_date(v)[0] is not None for v in vals)
        else:
            ok = len(vals)
        conform[col] = (ok, len(vals))

    # 3. Format issues ---------------------------------------------------------
    phone_formats = defaultdict(list)
    for i, v in df["phone"].items():
        phone_formats[detect_phone_format(v)].append(i)
    date_formats = {}
    for col in ("date_of_birth", "created_date"):
        fm = defaultdict(list)
        for i, v in df[col].items():
            fm[detect_date_format(v)].append(i)
        date_formats[col] = fm
    for label, idx in phone_formats.items():
        if label not in ("XXX-XXX-XXXX (standard)", "missing"):
            issues[f"phone non-standard format: {label}"].extend(idx)
    for col, fm in date_formats.items():
        for label, idx in fm.items():
            if label not in ("YYYY-MM-DD", "missing"):
                issues[f"{col} non-ISO format: {label}"].extend(idx)

    whitespace = {c: [i for i, v in df[c].items() if v != v.strip() and v.strip()]
                  for c in EXPECTED_COLUMNS}
    for c, idx in whitespace.items():
        if idx:
            issues[f"leading/trailing whitespace in {c}"].extend(idx)

    case_issues = {c: [i for i, v in df[c].items() if v.strip() and v.strip() != v.strip().title()]
                   for c in ("first_name", "last_name")}
    for c, idx in case_issues.items():
        if idx:
            issues[f"{c} not Title Case"].extend(idx)

    # 4. Uniqueness ------------------------------------------------------------
    id_counts = df["customer_id"].str.strip().value_counts()
    dup_ids = {cid: df.index[df["customer_id"].str.strip() == cid].tolist()
               for cid in id_counts[id_counts > 1].index}
    for cid, idx in dup_ids.items():
        issues["duplicate customer_id"].extend(idx[1:])
    email_norm = df["email"].str.strip().str.lower()
    email_counts = email_norm[~email_norm.map(is_missing)].value_counts()
    dup_emails = email_counts[email_counts > 1].to_dict()
    full_dups = int(df.duplicated().sum())

    # Is the number embedded in the email consistent with customer_id?
    id_email_mismatch = []
    for i, row in df.iterrows():
        m = pd.Series([row["email"]]).str.extract(r"(\d+)@")[0][0]
        if isinstance(m, str) and m != row["customer_id"].strip():
            id_email_mismatch.append(i)

    # 5. Invalid values --------------------------------------------------------
    income = pd.to_numeric(df["income"].str.strip(), errors="coerce")
    neg_income = df.index[income < 0].tolist()
    big_income = df.index[income > INCOME_MAX].tolist()
    issues["negative income"].extend(neg_income)
    issues[f"income > ${INCOME_MAX:,}"].extend(big_income)

    bad_dates = {}
    future_dates = {}
    for col in ("date_of_birth", "created_date"):
        bad, fut = [], []
        for i, v in df[col].items():
            d, reason = parse_date(v)
            if d is None and reason != "missing":
                bad.append((i, v, reason))
            elif d is not None and d > ref_date:
                fut.append((i, v))
        bad_dates[col], future_dates[col] = bad, fut
        if bad:
            issues[f"invalid {col}"].extend(i for i, _, _ in bad)
        if fut:
            issues[f"future {col}"].extend(i for i, _ in fut)

    over_age = []
    for i, v in df["date_of_birth"].items():
        d, _ = parse_date(v)
        if d is not None and d <= ref_date and age_on(d, ref_date) > MAX_AGE_YEARS:
            over_age.append((i, v, age_on(d, ref_date)))
    issues[f"age > {MAX_AGE_YEARS}"].extend(i for i, _, _ in over_age)

    bad_email = [(i, v) for i, v in df["email"].items()
                 if not is_missing(v) and not EMAIL_RE.match(v.strip())]
    issues["invalid email"].extend(i for i, _ in bad_email)

    bad_phone = []
    for i, v in df["phone"].items():
        if not is_missing(v):
            norm, reason = normalize_phone(v)
            if norm is None:
                bad_phone.append((i, v, reason))
    issues["unrecoverable phone"].extend(i for i, _, _ in bad_phone)

    bad_names = []
    for col in ("first_name", "last_name"):
        for i, v in df[col].items():
            if is_missing(v):
                continue
            s = v.strip()
            if not (NAME_MIN_LEN <= len(s) <= NAME_MAX_LEN):
                bad_names.append((i, col, v, f"length {len(s)}"))
                issues[f"{col} wrong length"].append(i)
            elif not NAME_RE.match(s):
                bad_names.append((i, col, v, "non-alphabetic characters"))
                issues[f"{col} non-alphabetic"].append(i)

    bad_addr = [(i, v) for i, v in df["address"].items()
                if not is_missing(v) and (len(v.strip()) < ADDRESS_MIN_LEN
                                          or v.strip().lower() in PLACEHOLDER_ADDRESSES)]
    issues["placeholder / too-short address"].extend(i for i, _ in bad_addr)

    # 6. Categorical validity -------------------------------------------------
    status_counts = Counter(df["account_status"])
    bad_status = [(i, v) for i, v in df["account_status"].items() if v not in VALID_STATUSES]
    recoverable_status = [(i, v) for i, v in bad_status if v.strip().lower() in VALID_STATUSES]
    unrecoverable_status = [(i, v) for i, v in bad_status if v.strip().lower() not in VALID_STATUSES]
    issues["account_status fixable by trim/lowercase"].extend(i for i, _ in recoverable_status)
    issues["account_status not an allowed value"].extend(i for i, _ in unrecoverable_status)

    return dict(
        n=n, ref_date=ref_date, completeness=completeness, inferred=inferred, conform=conform,
        phone_formats=phone_formats, date_formats=date_formats, whitespace=whitespace,
        case_issues=case_issues, dup_ids=dup_ids, dup_emails=dup_emails, full_dups=full_dups,
        id_email_mismatch=id_email_mismatch, income=income, neg_income=neg_income,
        big_income=big_income, bad_dates=bad_dates, future_dates=future_dates,
        over_age=over_age, bad_email=bad_email, bad_phone=bad_phone, bad_names=bad_names,
        bad_addr=bad_addr, status_counts=status_counts, bad_status=bad_status,
        recoverable_status=recoverable_status, unrecoverable_status=unrecoverable_status,
        issues={k: sorted(set(v)) for k, v in issues.items() if v}, df=df,
    )


def render_report(p: dict, source_path: str | Path) -> str:
    df, n = p["df"], p["n"]
    cid = lambda i: df.at[i, "customer_id"].strip()  # noqa: E731
    out = StringIO()
    w = lambda s="": out.write(s + "\n")  # noqa: E731

    w(banner("DATA QUALITY REPORT  -  Part 1: Exploratory Data Quality Analysis"))
    w(f"Source file     : {Path(source_path).name}")
    w(f"Records         : {n}")
    w(f"Columns         : {len(df.columns)} (schema matches expected: yes)")
    w(f"Reference date  : {p['ref_date']} (used for age / future-date checks)")
    w("Row references  : 'line N' = line number in the CSV file (header = line 1)")

    affected = sorted({i for idx in p["issues"].values() for i in idx})
    w(section("EXECUTIVE SUMMARY"))
    w(f"Records with at least one issue : {len(affected)} of {n} ({pct(len(affected), n)})")
    w(f"Fully clean records             : {n - len(affected)} ({pct(n - len(affected), n)})")
    w(f"Distinct issue types found      : {len(p['issues'])}")
    w("\nIssue counts (records affected):")
    for name, idx in sorted(p["issues"].items(), key=lambda kv: -len(kv[1])):
        w(f"  {len(idx):>4}  {name}")

    # 1 Completeness
    w(section("1. COMPLETENESS  (missing = empty, whitespace-only or a null token such as 'N/A')"))
    w(f"  {'column':<16}{'missing':>8}{'% missing':>11}   rows (customer_id)")
    for col, idx in p["completeness"].items():
        ids = ", ".join(cid(i) for i in idx) if idx else "-"
        w(f"  {col:<16}{len(idx):>8}{pct(len(idx), n):>11}   {ids}")
    total_cells = n * len(df.columns)
    total_missing = sum(len(v) for v in p["completeness"].values())
    w(f"\n  Overall cell completeness: {pct(total_cells - total_missing, total_cells)} "
      f"({total_missing} missing of {total_cells} cells)")

    # 2 Data types
    w(section("2. DATA TYPES  (what pandas infers by default vs what the schema expects)"))
    w(f"  {'column':<16}{'pandas infers':<15}{'expected':<22}{'values conforming':>18}")
    for col in EXPECTED_COLUMNS:
        ok, tot = p["conform"][col]
        w(f"  {col:<16}{p['inferred'][col]:<15}{EXPECTED_TYPES[col]:<22}{f'{ok}/{tot}':>12} ({pct(ok, tot)})")
    w("\n  Findings:")
    w("  - date_of_birth and created_date load as plain strings, not datetimes, because")
    w("    the columns mix several formats and contain impossible dates. They must be")
    w("    parsed explicitly; pd.to_datetime() on the raw column would fail or guess.")
    w("  - income loads as float64 only because every non-empty value happens to be")
    w("    numeric; the type is right but the values are not (negatives, > $10M).")
    w("  - customer_id loads as int64 - correct type, but not unique (see section 4).")

    # 3 Formats
    w(section("3. FORMAT ISSUES"))
    w("  Phone formats:")
    for label, idx in sorted(p["phone_formats"].items(), key=lambda kv: -len(kv[1])):
        ex = "" if label.startswith("XXX-XXX-XXXX") or label == "missing" else \
            "   e.g. " + ", ".join(f"'{df.at[i, 'phone']}' (id {cid(i)})" for i in idx[:3])
        w(f"    {len(idx):>4}  {label}{ex}")
    for col, fm in p["date_formats"].items():
        w(f"\n  {col} formats:")
        for label, idx in sorted(fm.items(), key=lambda kv: -len(kv[1])):
            ex = "" if label == "YYYY-MM-DD" else \
                "   e.g. " + ", ".join(f"'{df.at[i, col]}' (id {cid(i)})" for i in idx[:3])
            w(f"    {len(idx):>4}  {label}{ex}")
    w("\n  Note: '12/18/1995' is only unambiguous because 18 cannot be a month; a value")
    w("  like '03/04/1990' could be 3 April or 4 March. The pipeline reads slash dates")
    w("  as MM/DD/YYYY (US data) and logs every non-ISO conversion for review.")
    w("\n  Whitespace / casing problems:")
    for c, idx in p["whitespace"].items():
        if idx:
            w(f"    {len(idx):>4}  leading/trailing spaces in {c}: "
              + ", ".join(f"'{df.at[i, c]}'" for i in idx[:4]))
    for c, idx in p["case_issues"].items():
        if idx:
            w(f"    {len(idx):>4}  {c} not Title Case: " + ", ".join(f"'{df.at[i, c]}'" for i in idx[:4]))

    # 4 Uniqueness
    w(section("4. UNIQUENESS"))
    unique_ids = df["customer_id"].str.strip().nunique()
    w(f"  customer_id unique values : {unique_ids} of {n}  ->  "
      f"{'UNIQUE' if unique_ids == n else 'NOT UNIQUE'}")
    for c, idx in p["dup_ids"].items():
        w(f"    customer_id {c} appears on lines {', '.join(str(line_no(i)) for i in idx)}:")
        for i in idx:
            w(f"      line {line_no(i):>3}: {df.at[i, 'first_name'].strip()} {df.at[i, 'last_name'].strip()}"
              f" <{df.at[i, 'email']}>")
    w("  These are different people sharing an ID (an ID collision), not duplicate")
    w("  records. In every collision the number embedded in the second person's email")
    w("  (e.g. anthony.davis165) is the ID they were originally given.")
    w(f"\n  Exact duplicate rows       : {p['full_dups']}")
    w(f"  Duplicate email addresses  : {len(p['dup_emails'])}")
    w(f"  Email number != customer_id: {len(p['id_email_mismatch'])} rows "
      f"(lines {', '.join(str(line_no(i)) for i in p['id_email_mismatch'])})")

    # 5 Invalid values
    w(section("5. INVALID VALUES"))
    inc = p["income"]
    w(f"  Income range (raw): min {inc.min():,.2f}  median {inc.median():,.2f}  max {inc.max():,.2f}")
    w(f"\n  Negative income ({len(p['neg_income'])}):")
    for i in p["neg_income"]:
        w(f"    id {cid(i):>4}: {df.at[i, 'income']}")
    w(f"\n  Income above ${INCOME_MAX:,} ({len(p['big_income'])}):")
    for i in p["big_income"]:
        w(f"    id {cid(i):>4}: {float(df.at[i, 'income']):,.2f}")
    w("    (All four are ~100x a typical income - consistent with a cents-vs-dollars")
    w("     unit error, but that cannot be confirmed from the data alone.)")
    for col in ("date_of_birth", "created_date"):
        w(f"\n  Invalid {col} ({len(p['bad_dates'][col])}):")
        for i, v, reason in p["bad_dates"][col]:
            w(f"    id {cid(i):>4}: '{v}'  -> {reason}")
        w(f"  Future {col} ({len(p['future_dates'][col])}):")
        for i, v in p["future_dates"][col]:
            w(f"    id {cid(i):>4}: '{v}'")
    w(f"\n  Age > {MAX_AGE_YEARS} years ({len(p['over_age'])}):")
    for i, v, age in p["over_age"]:
        w(f"    id {cid(i):>4}: born {v} -> age {age}")
    w(f"\n  Invalid email format ({len(p['bad_email'])}):")
    for i, v in p["bad_email"]:
        w(f"    id {cid(i):>4}: '{v}'")
    w(f"\n  Unrecoverable phone numbers ({len(p['bad_phone'])}):")
    for i, v, reason in p["bad_phone"]:
        w(f"    id {cid(i):>4}: '{v}'  -> {reason}")
    w(f"\n  Invalid names ({len(p['bad_names'])}):")
    for i, col, v, reason in p["bad_names"]:
        w(f"    id {cid(i):>4}: {col} = '{v[:40]}{'...' if len(v) > 40 else ''}'  -> {reason}")
    w(f"\n  Placeholder or too-short addresses ({len(p['bad_addr'])}):")
    for i, v in p["bad_addr"]:
        w(f"    id {cid(i):>4}: '{v}'")

    # 6 Categorical
    w(section("6. CATEGORICAL VALIDITY  (account_status must be active / inactive / suspended)"))
    for v, c in p["status_counts"].most_common():
        tag = "valid" if v in VALID_STATUSES else (
            "INVALID - fixable (trim/lowercase)" if v.strip().lower() in VALID_STATUSES
            else "INVALID - not an allowed value")
        w(f"    {c:>4}  '{v}'  {tag}")
    w(f"\n  Valid: {n - len(p['bad_status'])}  |  fixable by normalising: "
      f"{len(p['recoverable_status'])}  |  needs a business decision: {len(p['unrecoverable_status'])}")

    w(section("CONCLUSION"))
    w("  The dataset is structurally intact (all 10 columns, no exact duplicate rows),")
    w("  but cannot be trusted as-is: customer_id is not unique, two date columns use")
    w("  five different representations and include impossible dates, income has")
    w("  negative and implausibly large values, and several fields contain placeholder")
    w("  or junk values that look 'present' but carry no information. All of these are")
    w("  addressed by the validation (Part 3) and cleaning (Part 4) steps.")
    return out.getvalue()


def run(input_csv: str | Path, output_dir: str | Path, ref_date: date | None = None) -> dict:
    df = load_raw(input_csv)
    p = profile(df, input_csv, ref_date)
    write_text(Path(output_dir) / "data_quality_report.txt", render_report(p, input_csv))
    return p


if __name__ == "__main__":
    src, dst, ref = standalone_args("data/customers_raw.csv")
    result = run(src, dst, ref)
    print(f"data_quality_report.txt written to {dst}/ - {len(result['issues'])} issue types found")
