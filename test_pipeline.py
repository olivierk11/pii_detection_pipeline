"""
test_pipeline.py - Unit and failure-mode tests.

Run with:  python -m pytest -q test_pipeline.py     (or)     python test_pipeline.py
"""
import tempfile
from datetime import date
from pathlib import Path

import pandas as pd

import cleaning
import masking
import pipeline
import validator
from utils import normalize_phone, parse_date

REF = date(2026, 12, 2)
RAW = Path(__file__).parent / "data" / "customers_raw.csv"


# --- normalisation -----------------------------------------------------------
def test_phone_normalisation():
    assert normalize_phone("(796) 800-5240") == ("796-800-5240", "ok")
    assert normalize_phone("525.663.5455") == ("525-663-5455", "ok")
    assert normalize_phone("+1-466-378-1509") == ("466-378-1509", "ok")
    assert normalize_phone("555-CALL-NOW")[0] is None
    assert normalize_phone("12345")[0] is None
    assert normalize_phone("000-000-0000000")[0] is None


def test_date_parsing():
    assert parse_date("March 25, 1972")[0] == date(1972, 3, 25)
    assert parse_date("21-04-1964")[0] == date(1964, 4, 21)
    assert parse_date("12/18/1995")[0] == date(1995, 12, 18)
    assert parse_date("2024-02-30") == (None, "impossible calendar date")
    assert parse_date("not-a-date") == (None, "unparseable text")


def test_title_case_keeps_mixed_case():
    assert cleaning.smart_title("JOSEPH") == "Joseph"
    assert cleaning.smart_title("o'brien") == "O'Brien"
    assert cleaning.smart_title("McDonald") == "McDonald"


# --- masking -----------------------------------------------------------------
def test_masking_rules_match_brief():
    assert masking.mask_name("John") == "J***"
    assert masking.mask_email("john.doe@gmail.com") == "j***@gmail.com"
    assert masking.mask_phone("555-123-4567") == "***-***-4567"
    assert masking.mask_address("1 Main Street") == "[MASKED ADDRESS]"
    assert masking.mask_dob("1985-03-15") == "1985-**-**"
    assert masking.mask_email("") == ""


# --- validator -----------------------------------------------------------------
def test_validator_catches_bad_row():
    df = pd.DataFrame([{
        "customer_id": "1", "first_name": "J0hn", "last_name": "Doe", "email": "bad",
        "phone": "123", "date_of_birth": "1800-01-01", "address": "short",
        "income": "-5", "account_status": "closed", "created_date": "2030-01-01"}])
    rules = {f.rule for f in validator.validate(df, ref_date=REF).errors}
    assert {"alphabetic", "email_format", "phone_valid", "age_max_150", "length_10_200",
            "range_0_10M", "allowed_value", "not_future"} <= rules


# --- end-to-end ------------------------------------------------------------------
def test_full_pipeline_passes_gates():
    with tempfile.TemporaryDirectory() as tmp:
        ctx = pipeline.run_pipeline(RAW, tmp, REF, "WARNING")
        assert not ctx.aborted
        assert ctx.data["post"].passed
        assert sum(ctx.data["leaks"].values()) == 0
        cleaned = pd.read_csv(Path(tmp) / "customers_cleaned.csv")
        assert cleaned["customer_id"].is_unique


def test_missing_file_fails_cleanly():
    with tempfile.TemporaryDirectory() as tmp:
        ctx = pipeline.run_pipeline(Path(tmp) / "nope.csv", tmp, REF, "CRITICAL")
        assert ctx.aborted
        assert ctx.steps[0].status == "FAILED" and "FileNotFoundError" in ctx.steps[0].error
        assert all(s.status == "SKIPPED" for s in ctx.steps[1:])
        report = (Path(tmp) / "pipeline_execution_report.txt").read_text()
        assert "Status          : FAILED" in report


def test_bad_schema_fails_cleanly():
    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / "bad.csv"
        pd.read_csv(RAW, dtype=str).drop(columns=["email"]).to_csv(bad, index=False)
        ctx = pipeline.run_pipeline(bad, tmp, REF, "CRITICAL")
        assert ctx.aborted and "SchemaError" in ctx.steps[0].error
        assert not (Path(tmp) / "customers_masked.csv").exists()


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print(f"PASS  {t.__name__}")
    print(f"\n{len(tests)} tests passed")
