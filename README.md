# PII Detection & Data Quality Validation Pipeline

A Python pipeline that takes a messy customer dataset, finds out what is wrong with it, detects personal information (PII), validates and cleans the data, masks the sensitive fields, and runs the whole process automatically with one command.

Built as a Data Engineering mini project for a fintech scenario: customer data collected from several sources, messy and full of sensitive information, has to be made trustworthy and safe before anyone else uses it.

---

## Results at a glance

| Metric | Before | After |
|---|---|---|
| Records | 220 | 220 (0 deleted) |
| Records with at least one issue | 88 (40%) | 72 flagged for review, all explained |
| Validation errors | 103 in 84 rows | **0** |
| Row pass rate | 61.8% | **100%** |
| Duplicate customer IDs | 4 | **0** |
| PII leaks in the masked file | n/a | **0** |

- **89 changes** made: 40 values blanked and flagged, 21 normalised, 12 trimmed, 12 names recovered, 4 IDs reassigned.
- **207 records (94%)** were rated critical PII risk: full name, date of birth, address, a contact channel and income together.
- All **4 quality gates** pass and all **8 tests** pass.

---

## Table of contents

1. [Project structure](#project-structure)
2. [Requirements](#requirements)
3. [Setup](#setup)
4. [How to run](#how-to-run)
5. [Outputs (deliverables)](#outputs-deliverables)
6. [How each part works](#how-each-part-works)
7. [Validation rules](#validation-rules)
8. [Cleaning strategy](#cleaning-strategy)
9. [Masking rules](#masking-rules)
10. [Pipeline design: logging, errors and quality gates](#pipeline-design-logging-errors-and-quality-gates)
11. [Tests](#tests)
12. [Known limitations and next steps](#known-limitations-and-next-steps)
13. [Troubleshooting](#troubleshooting)
14. [Data and privacy note](#data-and-privacy-note)

---

## Project structure

```
pii_pipeline/
├── config.py               # Schema, validation thresholds, regex patterns (single source of truth)
├── utils.py                # Safe CSV loading, null detection, date parsing, phone normalisation
├── profiling.py            # Part 1: exploratory data quality analysis
├── pii_detection.py        # Part 2: PII detection, risk scoring, re-identification check
├── validator.py            # Part 3: custom rule-based validator
├── cleaning.py             # Part 4: normalisation + "fix if certain, otherwise blank and flag"
├── masking.py              # Part 5: PII masking, leak check, re-identification analysis
├── pipeline.py             # Part 6: end-to-end orchestration
├── test_pipeline.py        # Unit tests and failure-mode tests
├── reflection.md           # Part 7: reflection on data quality and privacy
├── RUN_GUIDE.md            # Step-by-step guide to running the lab
├── README.md               # This file
├── requirements.txt        # Python dependencies
├── .gitignore
├── data/
│   └── customers_raw.csv   # Input dataset (220 records, 10 columns)
└── output/                 # Generated deliverables (see "Outputs")
```

---

## Requirements

- **Python 3.10 or newer** (tested on 3.10, 3.11 and 3.13)
- **pandas** 1.5 or newer (tested on pandas 2.3 and 3.x, with identical results)
- **pytest** (optional, only for running the tests)

No other libraries are needed. The validator is custom-built, so Pandera and Great Expectations are not required.

---

## Setup

Run these commands from inside the project folder.

**Windows (PowerShell)**

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

If activation fails with *"running scripts is disabled on this system"*, run this first; it only affects the current window:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

---

## How to run

### Run the whole pipeline (recommended)

```bash
python pipeline.py --ref-date 2026-12-02
```

This runs every part in order and writes all deliverables to `output/`.

| Option | Default | Purpose |
|---|---|---|
| `--input` | `data/customers_raw.csv` | Input CSV file |
| `--output-dir` | `output` | Folder for all generated files |
| `--ref-date` | today | Date used for the age and future-date checks (`YYYY-MM-DD`) |
| `--log-level` | `INFO` | Console log level (`DEBUG`, `INFO`, `WARNING`, ...) |

> **Why `--ref-date`?** Some checks depend on today's date, such as "is this birth date in the future?". Passing a fixed date makes every run reproducible. With `2026-12-02`, your numbers will match the ones in this README exactly.

### Run one part at a time

Each part can also run on its own, in this order:

```bash
python profiling.py --ref-date 2026-12-02       # Part 1
python pii_detection.py                         # Part 2
python validator.py --ref-date 2026-12-02       # Part 3
python cleaning.py --ref-date 2026-12-02        # Part 4
python masking.py                               # Part 5 (needs Part 4's output)
```

Each script also accepts an input file and an output folder: `python validator.py path/to/file.csv my_output --ref-date 2026-12-02`.

### Expected console output (full pipeline)

```
... | INFO | pipeline | DONE  1. Load raw data (0.00s) 220 rows x 10 columns; schema OK
... | INFO | pipeline | DONE  2. Profile data quality (...) 36 issue types; 88 records affected
... | INFO | pipeline | DONE  3. Validate raw data (...) 103 errors, 8 warnings, 84 rows failing
... | INFO | pipeline | DONE  4. Clean data (...) 89 changes; 220 rows kept
... | INFO | pipeline | DONE  5. Validate cleaned data (quality gate) (...) 0 errors, 0 warnings; quality gate PASSED
... | INFO | pipeline | DONE  6. Detect PII (...) 1519 PII values; 207 critical-risk records
... | INFO | pipeline | DONE  7. Mask PII (leak gate) (...) 220 rows masked; leak check PASSED
... | INFO | pipeline | DONE  8. Save outputs (...) 4 files written
... | INFO | pipeline | Pipeline finished: SUCCESS
```

For a full walkthrough with what to check in each file, see [RUN_GUIDE.md](RUN_GUIDE.md).

---

## Outputs (deliverables)

| Lab part | Deliverable | Location | What it contains |
|---|---|---|---|
| 1 | `data_quality_report.txt` | `output/` | Completeness, data types, formats, uniqueness, invalid values, categorical validity |
| 2 | `pii_detection_report.txt` | `output/` | PII catalogue, regex scan of every cell, risk tiers, re-identification check, breach impact |
| 3 | `validation_results.txt` | `output/` | Failures per rule and column, and every failing row with line number and value |
| 4 | `cleaning_log.txt` | `output/` | Cleaning strategy, every change (old → new, with reason), post-validation results |
| 4 | `customers_cleaned.csv` | `output/` | Cleaned data, plus a `dq_flags` column explaining every blank value |
| 5 | `masked_sample.txt` | `output/` | Before/after comparison, leak check, re-identification risk |
| 5 | `customers_masked.csv` | `output/` | Masked data, safe for internal use |
| 6 | `pipeline_execution_report.txt` | `output/` | Step status and timings, data metrics, quality gates, file checksums |
| 6 | `pipeline.log` | `output/` | Detailed timestamped log of the run |
| 7 | `reflection.md` | project folder | Reflection on issues, risk, trade-offs, validation, operations, lessons |
| — | Source code | project folder | All `.py` files |

---

## How each part works

### Part 1: Data quality profiling (`profiling.py`)

The raw file is loaded **with every value as text** (`dtype=str`, `keep_default_na=False`). If pandas guessed the types, a value like `2024-02-30` would silently become empty and the evidence would be lost. The profiler then measures six dimensions:

| Dimension | Key finding |
|---|---|
| Completeness | 99% of cells filled; `address` 2.3% missing (including `N/A`), four other columns 1.8% each |
| Data types | Both date columns load as text, because they mix formats and contain impossible dates |
| Formats | 8 phones not in `XXX-XXX-XXXX`; dates in 5 different representations |
| Uniqueness | `customer_id` **not unique**: IDs 31, 57, 61 and 64 each used by two different people |
| Invalid values | 4 negative incomes, 4 above $10M, 4 impossible birth dates, 4 future birth dates, 4 ages over 150 |
| Categorical | 12 invalid `account_status` values: 8 fixable by trimming and lowercasing, 4 needing a business decision |

### Part 2: PII detection (`pii_detection.py`)

PII is detected in two complementary ways:

1. **Schema-based catalogue:** each column is classified by category and sensitivity. 7 of the 10 columns are PII.
2. **Regex content scan:** patterns for email, phone, vanity phone, date, street address and ZIP code are run against **every cell of every column**, so PII in an unexpected column would still be caught.

Risk is then quantified per field, per record (CRITICAL / HIGH / MEDIUM-LOW) and for combinations of quasi-identifiers (a k-anonymity check). Key findings:

- 213 of 216 emails follow `first.last<id>@`, so **the email is a hidden copy of the name**.
- Exact date of birth + ZIP code is unique for **all 208** records that have both. Removing names alone does not prevent re-identification.

### Part 3: Validation (`validator.py`)

A **custom rule engine**. Each rule is a small named function with a severity. Every failure is reported with its CSV line number, customer ID, column, rule and offending value. The same rules run on both the raw and the cleaned data. See [Validation rules](#validation-rules).

Why custom rather than Pandera or Great Expectations: no extra dependencies, one readable function per rule, and precise row/column failure reports.

### Part 4: Cleaning (`cleaning.py`)

Normalises formats, then applies the strategy *"fix if certain, otherwise blank and flag"*. After cleaning, the validators are re-run to confirm: **103 errors → 0**. See [Cleaning strategy](#cleaning-strategy).

### Part 5: Masking (`masking.py`)

Applies the masking rules to the cleaned data, then re-scans the output with detection regexes to prove nothing leaked. It also measures how many people can still be singled out. See [Masking rules](#masking-rules).

### Part 6: Pipeline (`pipeline.py`)

Runs everything in order:

```
Load → Profile → Validate (raw) → Clean → Validate (cleaned) → Detect PII → Mask → Save → Report
```

See [Pipeline design](#pipeline-design-logging-errors-and-quality-gates).

### Part 7: Reflection (`reflection.md`)

Covers the top 5 data quality issues, the risk assessment, masking trade-offs, validation strategy, production operations and lessons learned.

---

## Validation rules

All thresholds and patterns live in `config.py`.

| Column | Rule | Severity |
|---|---|---|
| `customer_id` | Present, positive integer, unique | ERROR |
| `first_name`, `last_name` | Present, 2–50 characters, letters only (apostrophe, hyphen and space allowed between letters, e.g. O'Brien) | ERROR |
| `email` | Present, valid `local@domain.tld` format | ERROR |
| `phone` | Present, normalisable to a valid 10-digit North American number | ERROR |
| `phone` | Stored as `XXX-XXX-XXXX` | WARNING |
| `date_of_birth` | Present, `YYYY-MM-DD`, a real calendar date, not in the future, age ≤ 150 | ERROR |
| `address` | Present, 10–200 characters, not a placeholder such as `1 A St` | ERROR |
| `income` | Present, numeric, between 0 and $10,000,000 | ERROR |
| `account_status` | Present, one of `active`, `inactive`, `suspended` | ERROR |
| `created_date` | Present, `YYYY-MM-DD`, a real calendar date, not in the future | ERROR |
| Cross-field | `created_date` is not before `date_of_birth` | ERROR |

- **ERROR** means the value breaks a rule.
- **WARNING** means the value is valid but formatted differently; the cleaner fixes these automatically.
- When validating cleaned data, a blank value is allowed only where the cleaner deliberately blanked it and recorded the reason in `dq_flags`.

---

## Cleaning strategy

| Action | When it is used | Examples |
|---|---|---|
| **Fix** | The correct value is certain | Trim whitespace, Title Case names, lowercase status, convert `March 25, 1972` → `1972-03-25`, `(796) 800-5240` → `796-800-5240` |
| **Recover** | Corrupted names, when the email proves who the person is | `O'Br13n` → `Gonzalez` from `matthew.gonzalez133@…`, only if the *other* name on the row matches the email |
| **Reassign** | Duplicate customer IDs | The first person keeps the ID; the second gets the number embedded in their email if it is free (`anthony.davis165` → 165), otherwise the next free ID |
| **Blank + flag** | Anything that cannot be fixed with certainty | Invalid email, junk phone, impossible or future dates, negative or > $10M income, placeholder address, status such as `closed` |
| **Delete** | Exact duplicate rows only | None found in this dataset |

Principles:

- **Never invent data.** No placeholders such as "Unknown" are used, because they look like real values.
- **Never silently delete.** The rest of a record is still valuable, and deletion hides the problem from the people who must fix it.
- **Always explain.** Every blank in `customers_cleaned.csv` has a matching entry in `dq_flags`, and the pipeline checks this.

---

## Masking rules

| Field | Rule | Example |
|---|---|---|
| First / last name | First initial + `***` | `John` / `Doe` → `J***` / `D***` |
| Email | First character + `***@domain` | `john.doe@gmail.com` → `j***@gmail.com` |
| Phone | Last 4 digits only | `555-123-4567` → `***-***-4567` |
| Address | Fully redacted | → `[MASKED ADDRESS]` |
| Date of birth | Year only | `1985-03-15` → `1985-**-**` |
| Kept unchanged | `customer_id`, `income`, `account_status`, `created_date`, `dq_flags` | |

Blank values stay blank. The leak check re-scans the masked file and finds **0** full emails, phone numbers, birth dates, street addresses or names.

> **Important:** this masking is **pseudonymisation, not anonymisation**. Initials + birth year are still unique for 97% of records, exact income is unique for every record, and `customer_id` links straight back to the raw data. The masked file is suitable for **internal** analytics behind access controls. Before sharing externally:
>
> - remove the initials,
> - replace `customer_id` with a random token,
> - put income into bands (e.g. $25k),
> - use 5-year birth-year bands,
> - re-check that every combination of visible columns matches at least *k* people (e.g. k ≥ 5).

---

## Pipeline design: logging, errors and quality gates

### Steps

| # | Step | Type | On failure |
|---|---|---|---|
| 1 | Load raw data | Critical | Run stops |
| 2 | Profile data quality | Report only | Recorded; run continues |
| 3 | Validate raw data | Report only | Recorded; run continues |
| 4 | Clean data | Critical | Run stops |
| 5 | Validate cleaned data | Critical, **quality gate** | Run stops if any error remains or any blank is unexplained |
| 6 | Detect PII | Report only | Recorded; run continues |
| 7 | Mask PII | Critical, **leak gate** | Run stops if any PII leaks |
| 8 | Save outputs | Critical | Run stops |
| 9 | Write execution report | Always | Written in a `finally` block, even on failure |

### Production features

- **Logging:** every step logs its start, finish, timing and result to the console and to `output/pipeline.log`.
- **Error handling:** each step runs inside `run_step()`, which catches the exception, logs a traceback and records the outcome. A failed critical step marks every later step as `SKIPPED`.
- **Clear input errors:** a missing file raises `FileNotFoundError`, an unreadable CSV raises `PipelineError`, and missing columns raise `SchemaError`, each with a readable message.
- **Quality gates:** nothing is published if the cleaned data is invalid or the masked data leaks PII.
- **Safe writes:** CSVs are written to a temporary file and then renamed, so a crash never leaves a half-written file.
- **Audit trail:** the execution report lists each output file with its size, row count and SHA-256 checksum.
- **Exit codes:** `0` on success and `1` on failure, so a scheduler can alert.
- **Reproducible:** `--ref-date` fixes the date used for time-based checks.

### Try the error handling

```bash
python pipeline.py --input data/does_not_exist.csv --output-dir output_fail_demo
```

Step 1 fails with `FileNotFoundError` and steps 2–8 are skipped. The run ends with `Pipeline finished: FAILED` and exit code 1, and `output_fail_demo/pipeline_execution_report.txt` is still written.

### Running in production

Schedule `pipeline.py` daily, or whenever a new file lands. Cron is enough for a single job; Airflow or Dagster suit multiple sources. Alert on a non-zero exit code.

---

## Tests

```bash
python -m pytest -q test_pipeline.py
# or, without pytest:
python test_pipeline.py
```

| Test | What it checks |
|---|---|
| `test_phone_normalisation` | Different phone formats normalise correctly; junk numbers are rejected |
| `test_date_parsing` | Every supported date format parses; impossible and unparseable dates are rejected |
| `test_title_case_keeps_mixed_case` | `JOSEPH` → `Joseph`, `o'brien` → `O'Brien`, `McDonald` stays `McDonald` |
| `test_masking_rules_match_brief` | Each masking rule produces exactly the brief's example |
| `test_validator_catches_bad_row` | A row breaking many rules is caught by every relevant rule |
| `test_full_pipeline_passes_gates` | End-to-end run passes all gates and produces unique IDs |
| `test_missing_file_fails_cleanly` | A missing input stops the run, skips later steps and still writes the report |
| `test_bad_schema_fails_cleanly` | A missing column raises `SchemaError` and no masked file is written |

Expected result: `8 passed`.

---

## Known limitations and next steps

- **Minimum age:** 8 accounts were opened by customers under 18 (one at age 10). No rule in the brief catches this; a fintech would need a minimum-age rule at account opening.
- **Ambiguous dates:** slash dates such as `03/04/1990` are read as US month-first, because the addresses are in the US. Every conversion is logged for review.
- **Format is not ownership:** a phone or email can be valid in format and still not belong to the customer.
- **Suspected unit errors:** the 4 incomes above $10M look about 100× too large (possibly cents instead of dollars) but were flagged, not corrected, because this cannot be proven from the data.
- **Business decisions needed:** the status values `closed`, `unknown` and `ACTIVE-ish` were blanked and flagged rather than mapped to an allowed value.
- **Name casing:** names are Title Cased only when they are all upper case or all lower case, so mixed case such as `McDonald` is preserved.
- **Next steps:**
    - alerts when a column's error rate jumps,
    - a quarantine table for flagged rows with an owner and fix-by date,
    - tokenisation of `customer_id` for external sharing,
    - versioning the rules in `config.py` alongside the code.

---

## Troubleshooting

| Problem | Cause | Fix |
|---|---|---|
| `Input file not found: data/customers_raw.csv` | Terminal is not in the project folder | `cd` into the project folder |
| `Input file not found: --ref-date` | An old version of the code without `--ref-date` support | Replace the `.py` files with the latest version |
| `ModuleNotFoundError: No module named 'pandas'` | Virtual environment not active, or packages not installed | Activate it, then `pip install -r requirements.txt` |
| `'python' is not recognized` (Windows) | Python is not on your PATH | Use `py`, or reinstall Python with "Add to PATH" ticked |
| `running scripts is disabled` (Windows) | PowerShell execution policy | `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` |
| `masking.py` cannot find the cleaned file | Part 4 has not been run | Run `python cleaning.py --ref-date 2026-12-02` first |
| Counts differ slightly from this README | `--ref-date` was left off | Add `--ref-date 2026-12-02` |
| Data types show `object` instead of `str` | pandas 2 rather than 3 | Nothing to fix; both mean text |
| `PermissionError` on Windows | An output file is open in Excel or another program | Close it and run again |

---

## Data and privacy note

The dataset is **synthetic**: all email addresses use reserved `example.com`-style domains, and no record belongs to a real person. It is therefore safe to keep in this repository for learning purposes.

With real customer data:

- the raw and cleaned files would **never** be committed to version control;
- only the masked output would leave a restricted environment;
- the masked output would leave only after the extra generalisation steps described in [Masking rules](#masking-rules).
