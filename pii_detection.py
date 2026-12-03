"""
pii_detection.py - Part 2: Detect personally identifiable information (PII).

Two complementary approaches:
  1. Schema-based classification - what each column is *supposed* to hold,
     with a sensitivity rating.
  2. Content-based regex scanning - every cell of every column is scanned for
     email, phone, date, street-address and ZIP patterns, so PII that has leaked
     into the "wrong" column is still caught.

Risk is then quantified per field, per record, and for combinations of
quasi-identifiers (re-identification risk). Produces pii_detection_report.txt.

Run standalone:  python pii_detection.py [input_csv] [output_dir]
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from io import StringIO
from pathlib import Path

import pandas as pd

from config import EMAIL_NAME_RE, EXPECTED_COLUMNS
from utils import banner, is_missing, load_raw, parse_date, pct, section, standalone_args, write_text

# ---------------------------------------------------------------------------
# Detection patterns (deliberately looser than validation patterns: for PII
# detection a false positive is cheaper than a miss)
# ---------------------------------------------------------------------------
PII_PATTERNS: dict[str, re.Pattern] = {
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "phone": re.compile(r"(?<!\d)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}(?!\d)"),
    "vanity_phone": re.compile(r"\b\d{3}-[A-Z]{4}-[A-Z]{3}\b"),
    "date": re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}[/-]\d{1,2}[/-]\d{4}\b"
                       r"|\b[A-Z][a-z]+ \d{1,2}, \d{4}\b"),
    "street_address": re.compile(
        r"\b\d{1,6}\s+(?:[A-Za-z]+\s)+(?:Street|St|Avenue|Ave|Road|Rd|Lane|Ln|Drive|Dr"
        r"|Court|Ct|Boulevard|Blvd|Way)\b"),
    "zip_code": re.compile(r"\b[A-Z]{2}\s\d{5}(?:-\d{4})?\b"),
}

# Schema-based catalogue: column -> (PII category, identifier type, sensitivity, why)
PII_CATALOG = {
    "customer_id": ("Internal identifier", "Indirect", "LOW",
                    "Not PII on its own, but links every other field to one person."),
    "first_name": ("Name", "Direct identifier", "MEDIUM",
                   "Identifies a person when combined with any other field."),
    "last_name": ("Name", "Direct identifier", "MEDIUM",
                  "Identifies a person when combined with any other field."),
    "email": ("Contact info", "Direct identifier", "HIGH",
              "Unique to a person; enables phishing and account-takeover attempts."),
    "phone": ("Contact info", "Direct identifier", "HIGH",
              "Unique to a person; enables SIM-swap, smishing and vishing fraud."),
    "date_of_birth": ("Sensitive personal data", "Quasi-identifier", "HIGH",
                      "Common identity-verification secret; with ZIP it can re-identify people."),
    "address": ("Sensitive personal data", "Direct identifier", "HIGH",
                "Physical location; enables mail fraud, stalking and re-identification."),
    "income": ("Financial data", "Sensitive attribute", "HIGH",
               "Not identifying alone, but harmful if disclosed next to a name."),
    "account_status": ("Account data", "Attribute", "LOW",
                       "Low sensitivity; 'suspended' could still be embarrassing if linked."),
    "created_date": ("Account data", "Quasi-identifier (weak)", "LOW",
                     "Low sensitivity; weakly narrows down who a record belongs to."),
}

DIRECT_CONTACT = ("email", "phone")
FULL_PROFILE = ("first_name", "last_name", "date_of_birth", "address")


def _zip(address: str) -> str | None:
    m = re.search(r"\b[A-Z]{2}\s(\d{5})\b", str(address))
    return m.group(1) if m else None


def detect(df: pd.DataFrame) -> dict:
    n = len(df)

    # 1. Content scan: every pattern x every column -------------------------
    matrix = {col: {} for col in EXPECTED_COLUMNS}
    occurrences = Counter()
    for col in EXPECTED_COLUMNS:
        for name, pat in PII_PATTERNS.items():
            hits = df[col].map(lambda v, p=pat: len(p.findall(str(v))) if not is_missing(v) else 0)
            matrix[col][name] = int((hits > 0).sum())
            occurrences[name] += int(hits.sum())

    expected_home = {"email": "email", "phone": "phone", "vanity_phone": "phone",
                     "date": ("date_of_birth", "created_date"),
                     "street_address": "address", "zip_code": "address"}
    unexpected = []
    for col, hits in matrix.items():
        for name, count in hits.items():
            home = expected_home[name]
            home = home if isinstance(home, tuple) else (home,)
            if count and col not in home:
                unexpected.append((col, name, count))

    # 2. Per-field presence ------------------------------------------------
    present = {col: int((~df[col].map(is_missing)).sum()) for col in EXPECTED_COLUMNS}

    # Emails that spell out the owner's name (first.last@...) - the email is a
    # second copy of the name, which matters for masking.
    name_in_email = int(df["email"].map(
        lambda v: bool(EMAIL_NAME_RE.match(str(v).strip().lower()))).sum())

    # 3. Per-record exposure -------------------------------------------------
    has = {c: ~df[c].map(is_missing) for c in EXPECTED_COLUMNS}
    full_profile = has["first_name"] & has["last_name"] & has["date_of_birth"] & has["address"]
    contactable = has["email"] | has["phone"]
    critical = full_profile & contactable & has["income"]
    high = (has["first_name"] | has["last_name"]) & contactable & ~critical
    tier_counts = {"CRITICAL": int(critical.sum()), "HIGH": int(high.sum()),
                   "MEDIUM/LOW": int(n - critical.sum() - high.sum())}

    # 4. Re-identification risk (k-anonymity on quasi-identifiers) -----------
    dob = df["date_of_birth"].map(lambda v: parse_date(v)[0])
    zips = df["address"].map(_zip)
    qi = pd.DataFrame({"dob": dob.map(lambda d: d.isoformat() if d else None),
                       "zip": zips,
                       "year": dob.map(lambda d: d.year if d else None)})
    qi_valid = qi.dropna(subset=["dob", "zip"])   # version-independent missing check
    k_dob_zip = qi_valid.groupby(["dob", "zip"]).size()
    unique_dob_zip = int((k_dob_zip == 1).sum())
    k_year_zip = qi_valid.groupby(["year", "zip"]).size()
    unique_year_zip = int((k_year_zip == 1).sum())
    k_year = qi_valid.groupby(["year"]).size()
    unique_year = int((k_year == 1).sum())

    return dict(n=n, matrix=matrix, occurrences=occurrences, unexpected=unexpected,
                present=present, name_in_email=name_in_email, tier_counts=tier_counts,
                qi_n=len(qi_valid), unique_dob_zip=unique_dob_zip,
                unique_year_zip=unique_year_zip, unique_year=unique_year,
                pii_cells=sum(present[c] for c in EXPECTED_COLUMNS
                              if PII_CATALOG[c][2] in ("HIGH", "MEDIUM")))


def render_report(r: dict) -> str:
    n = r["n"]
    out = StringIO()
    w = lambda s="": out.write(s + "\n")  # noqa: E731

    w(banner("PII DETECTION REPORT  -  Part 2: Detect Personally Identifiable Information"))
    w(f"Records scanned : {n}")
    w(f"Columns scanned : {len(EXPECTED_COLUMNS)} (every cell, not just the 'obvious' columns)")
    w(f"PII cells found : {r['pii_cells']} medium/high-sensitivity values")

    w(section("1. PII IDENTIFICATION  (schema-based classification)"))
    w(f"  {'column':<15}{'category':<25}{'type':<25}{'sensitivity':<12}{'present':>8}")
    for col in EXPECTED_COLUMNS:
        cat, typ, sens, _ = PII_CATALOG[col]
        w(f"  {col:<15}{cat:<25}{typ:<25}{sens:<12}{r['present'][col]:>8}")
    w("\n  PII columns: 7 of 10 (names, email, phone, DOB, address, income).")
    w("  Direct identifiers point at one person on their own (email, phone, address,")
    w("  full name). Quasi-identifiers (DOB, ZIP code) identify people in combination.")
    w(f"\n  Hidden PII: {r['name_in_email']} of {r['present']['email']} emails follow the pattern")
    w("  first.last<id>@domain, so the email address is a second copy of the person's")
    w("  full name. Masking the name columns alone would NOT anonymise these records.")

    w(section("2. REGEX DETECTION  (content scan - cells matching each pattern, by column)"))
    pats = list(PII_PATTERNS)
    w("  " + f"{'column':<15}" + "".join(f"{p:>15}" for p in pats))
    for col in EXPECTED_COLUMNS:
        w("  " + f"{col:<15}" + "".join(f"{r['matrix'][col][p]:>15}" for p in pats))
    w("\n  Patterns used:")
    for name, pat in PII_PATTERNS.items():
        w(f"    {name:<15} {pat.pattern}")
    w("\n  Total pattern occurrences across the file:")
    for name in pats:
        w(f"    {name:<15} {r['occurrences'][name]:>5}")
    if r["unexpected"]:
        w("\n  PII found OUTSIDE its expected column:")
        for col, name, c in r["unexpected"]:
            w(f"    {c} x {name} in '{col}'")
    else:
        w("\n  No PII pattern was found outside its expected column (no leakage into")
        w("  free-text or ID fields).")
    w("\n  Why regex counts differ from 'present' counts: the phone pattern does not")
    w("  match '12345' or '555-CALL-NOW' (vanity numbers are caught by their own")
    w("  pattern), but it DOES match the 10-digit run inside '000-000-0000000' -")
    w("  detection patterns are deliberately loose, unlike validation patterns. The")
    w("  email pattern skips malformed values such as 'not-an-email'. Malformed values")
    w("  are a quality problem, but they may still be someone's real (mistyped) data,")
    w("  so the masking step masks them all the same.")

    w(section("3. RISK QUANTIFICATION"))
    w("  a) Per-field exposure")
    for col in EXPECTED_COLUMNS:
        cat, _, sens, why = PII_CATALOG[col]
        if sens == "LOW":
            continue
        w(f"    {col:<15}{sens:<8}{r['present'][col]:>4} records ({pct(r['present'][col], n)})  {why}")

    w("\n  b) Per-record exposure tier")
    w("    CRITICAL   = full name + DOB + address + (email or phone) + income")
    w("    HIGH       = a name + (email or phone), but not the full CRITICAL set")
    w("    MEDIUM/LOW = everything else")
    for tier, c in r["tier_counts"].items():
        w(f"    {tier:<11}{c:>4} records ({pct(c, n)})")

    w("\n  c) Re-identification risk from quasi-identifiers (k-anonymity check)")
    w(f"    Records with a valid DOB and ZIP code         : {r['qi_n']}")
    w(f"    Unique on (exact DOB + ZIP)                   : {r['unique_dob_zip']} "
      f"({pct(r['unique_dob_zip'], r['qi_n'])})")
    w(f"    Unique on (birth year + ZIP)                  : {r['unique_year_zip']} "
      f"({pct(r['unique_year_zip'], r['qi_n'])})")
    w(f"    Unique on (birth year only)                   : {r['unique_year']} "
      f"({pct(r['unique_year'], r['qi_n'])})")
    w("    -> Even with names, email and phone removed, DOB + ZIP singles out almost")
    w("       every customer. Generalising DOB to year and removing the address (as the")
    w("       Part 5 masking does) is what actually breaks this linkage.")

    w("\n  d) Breach impact assessment")
    crit = r["tier_counts"]["CRITICAL"]
    w(f"    If this file leaked, {crit} customers ({pct(crit, n)}) would be exposed with everything")
    w("    an attacker needs for identity theft: name, date of birth, home address, a")
    w("    contact channel and income. Concretely:")
    w("    - Identity fraud: name + DOB + address answer most knowledge-based identity")
    w("      checks used to open credit or reset accounts.")
    w("    - Targeted phishing / SIM-swap: email and phone plus personal details make")
    w("      convincing pretexts; income lets attackers pick the most valuable victims.")
    w("    - Regulatory: personal and financial data of this kind is covered by")
    w("      privacy laws such as GDPR, POPIA (South Africa) and US state laws like CCPA;")
    w("      a fintech is also subject to financial-sector rules (e.g. GLBA in the US).")
    w("      A breach typically triggers notification duties and possible fines.")
    w("    - Reputational: loss of customer trust is usually the largest long-term cost")
    w("      for a financial services company.")
    w("    Overall risk rating: HIGH - the file must not leave a restricted environment")
    w("    unmasked.")

    w(section("4. RECOMMENDED CONTROLS"))
    w("  - Mask or tokenise all HIGH fields before data leaves production (Part 5).")
    w("  - Treat email as a name field too, since it embeds first.last.")
    w("  - Restrict raw-file access by role; encrypt at rest and in transit.")
    w("  - Keep income and DOB out of analytics extracts unless needed, or generalise")
    w("    them (income bands, birth year).")
    w("  - Log and audit every access to unmasked data.")
    return out.getvalue()


def run(input_csv: str | Path, output_dir: str | Path, df: pd.DataFrame | None = None) -> dict:
    df = load_raw(input_csv) if df is None else df
    result = detect(df)
    write_text(Path(output_dir) / "pii_detection_report.txt", render_report(result))
    return result


if __name__ == "__main__":
    src, dst, _ = standalone_args("data/customers_raw.csv")
    res = run(src, dst)
    print(f"pii_detection_report.txt written to {dst}/ - {res['pii_cells']} PII cells found")
