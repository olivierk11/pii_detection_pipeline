"""
masking.py - Part 5: Mask PII before the data is shared.

Masking rules (from the brief):
  Names   : John / Doe            -> J*** / D***
  Email   : john.doe@gmail.com    -> j***@gmail.com
  Phone   : 555-123-4567          -> ***-***-4567
  Address : anything              -> [MASKED ADDRESS]
  DOB     : 1985-03-15            -> 1985-**-**

Masking is applied to the CLEANED data so formats are predictable. Blank values
stay blank (masking an empty value would falsely suggest data exists).
customer_id, income, account_status, created_date and dq_flags are kept so the
masked file is still useful for analytics (see reflection.md for the trade-off).

After masking, verify() re-scans the output with the Part 2 detection regexes to
prove no raw email, phone, full date of birth or street address survived.

Run standalone:  python masking.py [cleaned_csv] [output_dir]
"""
from __future__ import annotations

import re
import sys
from io import StringIO
from pathlib import Path

import pandas as pd

from utils import banner, section, standalone_args, write_text

MASKED_ADDRESS = "[MASKED ADDRESS]"


def _blank(v) -> bool:
    return v is None or (isinstance(v, float) and pd.isna(v)) or str(v).strip() == ""


def mask_name(v) -> str:
    return "" if _blank(v) else f"{str(v).strip()[0].upper()}***"


def mask_email(v) -> str:
    if _blank(v) or "@" not in str(v):
        return "" if _blank(v) else "***"
    local, domain = str(v).split("@", 1)
    return f"{local[:1]}***@{domain}"


def mask_phone(v) -> str:
    if _blank(v):
        return ""
    digits = re.sub(r"\D", "", str(v))
    return f"***-***-{digits[-4:]}" if len(digits) >= 4 else "***-***-****"


def mask_address(v) -> str:
    return "" if _blank(v) else MASKED_ADDRESS


def mask_dob(v) -> str:
    if _blank(v):
        return ""
    m = re.match(r"^(\d{4})-\d{2}-\d{2}$", str(v))
    return f"{m.group(1)}-**-**" if m else "****-**-**"


MASKERS = {
    "first_name": mask_name,
    "last_name": mask_name,
    "email": mask_email,
    "phone": mask_phone,
    "address": mask_address,
    "date_of_birth": mask_dob,
}


def mask(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col, fn in MASKERS.items():
        out[col] = out[col].map(fn)
    return out


# Leak patterns: anything here in the masked output means PII escaped.
LEAK_PATTERNS = {
    "full email (2+ chars before @)": re.compile(r"[A-Za-z0-9._%+-]{2,}@"),
    "full phone number": re.compile(r"\d{3}[-.\s]\d{3}[-.\s]\d{4}"),
    "full date of birth": re.compile(r"^\d{4}-\d{2}-\d{2}$"),
    "street address": re.compile(r"\d+\s+[A-Za-z]+\s+(?:Street|Avenue|Road|Lane|Drive|Court|Boulevard|Way)"),
    "name longer than initial": re.compile(r"^[A-Za-z]{2,}"),
}
LEAK_COLUMNS = {
    "full email (2+ chars before @)": ["email"],
    "full phone number": ["phone"],
    "full date of birth": ["date_of_birth"],
    "street address": ["address"],
    "name longer than initial": ["first_name", "last_name"],
}


def verify(masked: pd.DataFrame) -> dict[str, int]:
    leaks = {}
    for name, pat in LEAK_PATTERNS.items():
        leaks[name] = int(sum(masked[c].astype(str).str.contains(pat).sum()
                              for c in LEAK_COLUMNS[name]))
    return leaks


def reid_risk(cleaned: pd.DataFrame, masked: pd.DataFrame) -> dict:
    """Share of records unique on the quasi-identifiers left visible."""
    def uniq(frame, cols):
        f = frame[cols].replace("", pd.NA).dropna()
        sizes = f.groupby(cols).size()
        return int((sizes == 1).sum()), len(f)
    zip_ = cleaned["address"].str.extract(r"\b[A-Z]{2}\s(\d{5})\b")[0]
    before = cleaned.assign(zip=zip_)
    return {
        "before: name + DOB": uniq(before, ["first_name", "last_name", "date_of_birth"]),
        "before: DOB + ZIP": uniq(before, ["date_of_birth", "zip"]),
        "after:  initials + birth year": uniq(masked, ["first_name", "last_name", "date_of_birth"]),
        "after:  birth year only": uniq(masked, ["date_of_birth"]),
        "after:  exact income (kept)": uniq(masked, ["income"]),
    }


def render_sample(cleaned: pd.DataFrame, masked: pd.DataFrame, leaks: dict, risk: dict,
                  n_sample: int = 8) -> str:
    out = StringIO()
    w = lambda s="": out.write(s + "\n")  # noqa: E731
    w(banner("MASKED SAMPLE  -  Part 5: Mask PII (Before / After comparison)"))
    w(f"Records masked : {len(masked)}")
    w("Output file    : customers_masked.csv")
    w(section("MASKING RULES APPLIED"))
    w("  first_name / last_name : first initial + ***        John / Doe -> J*** / D***")
    w("  email                  : first char + ***@domain     john.doe@gmail.com -> j***@gmail.com")
    w("  phone                  : last 4 digits only          555-123-4567 -> ***-***-4567")
    w("  address                : fully redacted              -> [MASKED ADDRESS]")
    w("  date_of_birth          : year only                   1985-03-15 -> 1985-**-**")
    w("  Unchanged              : customer_id, income, account_status, created_date, dq_flags")
    w("  Blank values stay blank.")

    # Sample: first rows + a few edge cases (recovered names, blanked fields, reformatted phone)
    edge_ids = ["133", "139", "147", "155", "197", "210"]
    pick = list(cleaned.index[:n_sample - len(edge_ids)]) + \
        [i for i in cleaned.index if cleaned.at[i, "customer_id"] in edge_ids]
    w(section(f"BEFORE / AFTER  ({len(pick)} records: first rows + edge cases)"))
    fields = ["first_name", "last_name", "email", "phone", "date_of_birth", "address",
              "income", "account_status"]
    for i in pick:
        w(f"\n  customer_id {cleaned.at[i, 'customer_id']}"
          + (f"   [dq_flags: {cleaned.at[i, 'dq_flags']}]" if cleaned.at[i, "dq_flags"] else ""))
        w(f"    {'field':<15}{'BEFORE (cleaned)':<46}AFTER (masked)")
        for f in fields:
            b = cleaned.at[i, f] if cleaned.at[i, f] != "" else "(blank)"
            a = masked.at[i, f] if masked.at[i, f] != "" else "(blank)"
            w(f"    {f:<15}{str(b):<46}{a}")

    w(section("TABULAR VIEW  (first 10 masked rows)"))
    w(masked[["customer_id"] + fields].head(10).to_string(index=False))

    w(section("LEAK CHECK  (masked file re-scanned with detection regexes)"))
    for name, c in leaks.items():
        w(f"  {name:<34}{c:>4}  {'OK' if c == 0 else 'LEAK!'}")
    w(f"  RESULT: {'PASS - no unmasked PII found' if sum(leaks.values()) == 0 else 'FAIL'}")

    w(section("RE-IDENTIFICATION RISK  (records unique on the visible quasi-identifiers)"))
    for k, (u, tot) in risk.items():
        w(f"  {k:<32}{u:>4} of {tot:<4} unique ({100 * u / tot if tot else 0:.1f}%)")
    w("  Interpretation: the masking hides the values themselves - nobody can read an")
    w("  email, phone, address or full DOB - but it is PSEUDONYMISATION, not")
    w("  anonymisation. Initials + birth year still single out almost everyone, exact")
    w("  income is effectively unique, and customer_id links straight back to the raw")
    w("  record. That is acceptable for internal analytics behind access controls. For")
    w("  external sharing: drop or tokenise customer_id, drop the initials, band income")
    w("  (e.g. $25k bands) and generalise birth year (e.g. 5-year bands). See reflection.md.")
    return out.getvalue()


def run(cleaned_csv, output_dir, cleaned: pd.DataFrame | None = None):
    if cleaned is None:
        cleaned = pd.read_csv(cleaned_csv, dtype=str, keep_default_na=False)
    cleaned = cleaned.astype(str).replace("nan", "")
    masked = mask(cleaned)
    leaks = verify(masked)
    risk = reid_risk(cleaned, masked)
    out = Path(output_dir)
    masked.to_csv(out / "customers_masked.csv", index=False)
    write_text(out / "masked_sample.txt", render_sample(cleaned, masked, leaks, risk))
    return masked, leaks, risk


if __name__ == "__main__":
    src, dst, _ = standalone_args("output/customers_cleaned.csv")
    m, lk, _ = run(src, dst)
    print(f"customers_masked.csv + masked_sample.txt written to {dst}/ - leaks found: {sum(lk.values())}")
