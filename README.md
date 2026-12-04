# PII Detection & Data Quality Validation Pipeline

A Python pipeline that profiles, validates, cleans and masks a customer dataset.

## Quick start

```bash
pip install pandas            # only dependency (pytest optional)
python pipeline.py --ref-date 2026-12-02      # runs everything, writes output/
python -m pytest -q test_pipeline.py          # or: python test_pipeline.py
```

Each part can also run on its own:

```bash
python profiling.py       # Part 1 -> output/data_quality_report.txt
python pii_detection.py   # Part 2 -> output/pii_detection_report.txt
python validator.py       # Part 3 -> output/validation_results.txt
python cleaning.py        # Part 4 -> output/cleaning_log.txt, customers_cleaned.csv
python masking.py         # Part 5 -> output/masked_sample.txt, customers_masked.csv
python pipeline.py        # Part 6 -> all of the above + pipeline_execution_report.txt
```

## Files

| File | Purpose |
|------|---------|
| `config.py` | Schema, validation thresholds, regex patterns (single source of truth) |
| `utils.py` | Safe CSV loading, null detection, date parsing, phone normalisation |
| `profiling.py` | Part 1: exploratory data quality analysis |
| `pii_detection.py` | Part 2: schema + regex PII detection, risk quantification, k-anonymity |
| `validator.py` | Part 3: custom rule engine with row/column failure reporting |
| `cleaning.py` | Part 4: normalisation + "fix if certain, otherwise blank + flag" strategy |
| `masking.py` | Part 5: masking rules, leak re-scan, re-identification check |
| `pipeline.py` | Part 6: orchestration, logging, error handling, quality gates |
| `test_pipeline.py` | Unit tests and failure-mode tests |
| `data/customers_raw.csv` | Input |
| `reflection.md` | Part 7: reflection (written by hand, not generated) |
| `output/` | All generated deliverables + `pipeline.log` |

## Key design decisions

- Raw data is read **as text** so nothing is coerced silently.
- Nothing is invented: unfixable values are blanked and the reason goes in a `dq_flags` column.
- Rows are never deleted (except exact duplicates, of which there were none).
- The pipeline refuses to publish if the cleaned data fails validation or the masked data leaks PII.
- `--ref-date` makes age and future-date checks reproducible.
