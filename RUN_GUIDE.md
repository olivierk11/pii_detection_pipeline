# Run Guide: PII Detection & Data Quality Pipeline

This guide takes you from an unzipped folder to every lab deliverable, one step at a time. Each step gives you:

- the command to type,
- the line you should see in the terminal,
- what to check in the file it creates.

If your terminal shows the same thing, the step worked and you can move on.

Allow about 15 minutes. Commands are shown for **Windows (PowerShell)** and **macOS / Linux**. Where only one command is shown, it is the same on both.

---

## Step 0: Before you start

### 0.1 Check Python is installed (3.10 or newer)

| Windows | macOS / Linux |
|---|---|
| `py --version` | `python3 --version` |

You should see `Python 3.10.x` or higher. If you get "not found", install Python from python.org. On Windows, tick **"Add python.exe to PATH"** in the installer, then reopen the terminal.

### 0.2 Unzip the project and open a terminal inside it

Unzip `pii_pipeline.zip`. On Windows, right-click it and choose **Extract All**; on a Mac, double-click it. Then open a terminal **inside the `pii_pipeline` folder**:

- **Windows:** open the folder in File Explorer, click the address bar, type `powershell`, and press Enter.
- **macOS:** right-click the folder and choose **New Terminal at Folder**, or run `cd path/to/pii_pipeline`.

Check you are in the right place:

| Windows | macOS / Linux |
|---|---|
| `dir` | `ls` |

You should see these files:

```
config.py   utils.py   profiling.py   pii_detection.py   validator.py
cleaning.py   masking.py   pipeline.py   test_pipeline.py
README.md   RUN_GUIDE.md   reflection.md   requirements.txt   data/
```

> **Important:** run every command in this guide from this folder. Running from anywhere else causes `Input file not found: data/customers_raw.csv`.

The folder may already contain an `output/` folder from my run. You can delete it first if you want to generate everything yourself from scratch:

| Windows | macOS / Linux |
|---|---|
| `Remove-Item -Recurse -Force output` | `rm -rf output` |

---

## Step 1: Set up the environment

### 1.1 Create and activate a virtual environment

This keeps the lab's packages separate from the rest of your computer.

| Windows | macOS / Linux |
|---|---|
| `py -m venv .venv` | `python3 -m venv .venv` |
| `.venv\Scripts\Activate.ps1` | `source .venv/bin/activate` |

Your prompt should now start with `(.venv)`.

> **Windows:** if activation fails with *"running scripts is disabled on this system"*, run the command below, then activate again. It only affects the current window.
> ```
> Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
> ```

From here on, the command is just `python` on every system, because the virtual environment provides it.

### 1.2 Install the packages

```
pip install -r requirements.txt
```

This installs `pandas`, which the pipeline needs, and `pytest`, which runs the tests.

Check it worked:

```
python -c "import pandas; print('pandas', pandas.__version__)"
```

You should see something like `pandas 2.x` or `pandas 3.x`. Either version works and gives identical results.

---

## A note on `--ref-date 2026-12-02`

Some checks depend on today's date, such as "is this date of birth in the future?" and "is this person older than 150?". Every command in this guide passes `--ref-date 2026-12-02`, so your numbers will **exactly match** the ones shown here, whatever day you run the lab.

If you leave the flag off, the scripts use today's date. A few counts can then change; for example, `created_date` 2026-12-03 stops counting as "future" once that date has passed.

---

## Step 2: Part 1, Data quality profile

```
python profiling.py --ref-date 2026-12-02
```

**Expected terminal output:**

```
data_quality_report.txt written to output/ - 36 issue types found
```

**Open `output/data_quality_report.txt` and check:**

- Executive summary: **88 of 220 records (40.0%)** have at least one issue.
- Section 1 (Completeness): `address` is 2.3% missing. The other affected columns (`first_name`, `email`, `phone`, `income`) are each 1.8% missing.
- Section 2 (Data types): `date_of_birth` is inferred as text, not a date.
  - pandas 2 shows the type as `object`; pandas 3 shows `str`. Both mean "text".
- Section 3 (Format issues): 8 phones aren't in `XXX-XXX-XXXX` (4 can be reformatted, 4 are junk such as `555-CALL-NOW`), and 4 birth dates aren't in ISO format.
- Section 4 (Uniqueness): `customer_id` is **NOT UNIQUE**. IDs 31, 57, 61 and 64 each appear twice.
- Section 5 (Invalid values):
  - 4 negative incomes
  - 4 incomes above $10M
  - 4 impossible dates of birth
  - 4 people aged over 150
- Section 6 (Categorical validity): 12 invalid `account_status` values. 8 can be fixed by trimming and lowercasing; 4 need a business decision.

---

## Step 3: Part 2, PII detection

```
python pii_detection.py
```

**Expected:**

```
pii_detection_report.txt written to output/ - 1519 PII cells found
```

**Open `output/pii_detection_report.txt` and check:**

- Section 1: 7 of the 10 columns are PII. **213 of 216 emails** contain the person's name.
- Section 2: the regex matrix shows that PII only appears in its own columns.
- Section 3b: **207 records (94.1%)** are rated CRITICAL.
- Section 3c: exact DOB + ZIP is unique for **208 of 208 (100%)** of the records that have both.
- Section 3d: breach impact. The overall rating is **HIGH**.

---

## Step 4: Part 3, Validation

```
python validator.py --ref-date 2026-12-02
```

**Expected:**

```
validation_results.txt written to output/ - 103 errors, 8 warnings, 84 rows failing
```

**Open `output/validation_results.txt` and check:**

- Summary: **RESULT: FAIL**. 136 rows pass (61.8%).
- "Failures by rule": every rule from the brief's table, with a failure count. Rules that failed are marked `<--`.
- "Detailed failures": each failing row by CSV line number and customer_id, with the column, rule and the bad value.

---

## Step 5: Part 4, Cleaning

```

```

**Expected:**

```
customers_cleaned.csv + cleaning_log.txt written to output/ - 89 changes; errors 103 -> 0
```

**Open `output/cleaning_log.txt` and check:**

- STRATEGY: how missing and invalid values were handled ("fix if certain, otherwise blank + flag").
- Summary by action:
  - BLANKED+FLAGGED 40
  - NORMALIZED 21
  - TRIMMED 12
  - RECOVERED 12
  - REASSIGNED 4
- POST-VALIDATION: this shows the validators were re-run on the cleaned data. Before: **103 errors, FAIL**. After: **0 errors, PASS**.
- "Blank values not explained by a dq_flag: 0 -> OK".
- The detailed change log shows every change as old value → new value, with the reason.

**Open `output/customers_cleaned.csv` and spot-check:**

- Phones look like `796-800-5240`, dates look like `1995-12-18`, and names look like `Joseph Martinez`.
- The new `dq_flags` column explains every blank value.
- Customer 165 (Anthony Davis) has the flag `customer_id_reassigned`.

---

## Step 6: Part 5, Masking

This step needs `output/customers_cleaned.csv` from Step 5, so run Step 5 first.

```
python masking.py
```

**Expected:**

```
customers_masked.csv + masked_sample.txt written to output/ - leaks found: 0
```

**Open `output/masked_sample.txt` and check:**

- Before/after pairs such as `Linda` → `L***`, `linda.smith1@example.net` → `l***@example.net`, `450-428-3286` → `***-***-3286`, `1992-02-22` → `1992-**-**`, and the address → `[MASKED ADDRESS]`.
- LEAK CHECK: **PASS - no unmasked PII found**.
- RE-IDENTIFICATION RISK: initials + birth year are still unique for 97.1% of records. The reflection discusses this.

---

## Step 7: Part 6, The full pipeline

This one command runs Parts 1–5 in order, and also writes the execution report and a log file:

```
python pipeline.py --ref-date 2026-12-02
```

**Expected terminal output** (your timestamps will differ):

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

**Open `output/pipeline_execution_report.txt` and check:**

- `Status : SUCCESS`
- STEPS: all 8 steps show SUCCESS, each with a timing.
- DATA METRICS: row pass rate **61.8% → 100.0%**.
- QUALITY GATES: all 4 show **[PASS]**.
- OUTPUT FILES: each file is listed with its size and checksum.

`output/pipeline.log` contains the detailed log of the run.

### 7.1 (Optional but recommended) Show the error handling working

The brief asks for error handling. This command proves it by pointing the pipeline at a file that doesn't exist:

```
python pipeline.py --input data/does_not_exist.csv --output-dir output_fail_demo
```

**Expected:**

- `FAIL 1. Load raw data - FileNotFoundError: Input file not found: data/does_not_exist.csv`
- Steps 2–8 are marked `SKIP`.
- The last line is `Pipeline finished: FAILED`.

The report is still written. Open `output_fail_demo/pipeline_execution_report.txt` and you'll see `Status : FAILED`. This is a good screenshot for your submission.

When you're done, delete the demo folder:

| Windows | macOS / Linux |
|---|---|
| `Remove-Item -Recurse -Force output_fail_demo` | `rm -rf output_fail_demo` |

---

## Step 8: Run the tests

```
python -m pytest -q test_pipeline.py
```

**Expected:**

```
........                                                                 [100%]
8 passed in 0.xxs
```

If pytest isn't installed, `python test_pipeline.py` runs the same 8 tests and finishes with `8 tests passed`.

---

## Step 9: Part 7, Reflection

`reflection.md` is in the main project folder, not in `output/`. It is written by hand, not generated by the code.

Read it through and make sure you can explain each point in your own words. Every number in it comes from the reports you just produced:

- the top 5 issues
- the risk assessment
- the masking trade-offs
- the validation strategy
- production operations
- lessons learned

To view it formatted, open it in VS Code and press `Ctrl+Shift+V` (`Cmd+Shift+V` on a Mac), or paste it into any Markdown viewer.

---

## Step 10: Final deliverables checklist

| Deliverable | Where it is | Produced by |
|---|---|---|
| ☐ `data_quality_report.txt` | `output/` | Step 2 or 7 |
| ☐ `pii_detection_report.txt` | `output/` | Step 3 or 7 |
| ☐ `validation_results.txt` | `output/` | Step 4 or 7 |
| ☐ `cleaning_log.txt` | `output/` | Step 5 or 7 |
| ☐ `customers_cleaned.csv` | `output/` | Step 5 or 7 |
| ☐ `masked_sample.txt` (+ `customers_masked.csv`) | `output/` | Step 6 or 7 |
| ☐ `pipeline_execution_report.txt` | `output/` | Step 7 |
| ☐ `reflection.md` | project folder | written by hand (Step 9) |
| ☐ Python source code | project folder (`*.py`) | — |

**To submit:** zip the whole `pii_pipeline` folder, but leave out the `.venv` folder. It is large and the marker doesn't need it. If your course asks for individual files, upload the list above.

---

## Troubleshooting

| Problem | Cause | Fix |
|---|---|---|
| `Input file not found: data/customers_raw.csv` | The terminal is not in the project folder | `cd` into `pii_pipeline` (Step 0.2) |
| `ModuleNotFoundError: No module named 'pandas'` | The virtual environment isn't active, or packages weren't installed | Activate it (Step 1.1), then `pip install -r requirements.txt` |
| `'python' is not recognized` (Windows) | Python isn't on your PATH | Use `py` instead of `python`, or reinstall Python with "Add to PATH" ticked |
| `running scripts is disabled` (Windows) | PowerShell's execution policy | Run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` |
| `masking.py` says file not found | Step 5 hasn't been run yet | Run `python cleaning.py --ref-date 2026-12-02` first |
| Your counts differ slightly from this guide | You left off `--ref-date 2026-12-02` | Add the flag; your counts will then match exactly |
| Data types show `object` instead of `str` | You have pandas 2 rather than 3 | Nothing to fix; both mean text |
| `PermissionError` when re-running on Windows | A report file is open in Excel or another program | Close the file and run again |
