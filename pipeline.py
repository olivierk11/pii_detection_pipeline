"""
pipeline.py - Part 6: End-to-end PII & data quality pipeline.

    Load -> Profile -> Validate(raw) -> Clean -> Validate(cleaned) -> Detect PII
         -> Mask -> Save -> Report

Production standards
  * Logging    : every step logs to the console and to output/pipeline.log.
  * Errors     : each step runs inside run_step(), which times it, catches the
                 exception, logs a traceback and records the outcome. A failure
                 in a CRITICAL step stops the run; a failure in a reporting step
                 is recorded and the run continues.
  * Gates      : the run fails (and nothing is published) if the cleaned data
                 still has validation errors, if any blank value is not explained
                 by a dq_flag, or if the masked output leaks PII.
  * Safe writes: CSV outputs are written to a temp file and renamed, so a crash
                 never leaves a half-written file for downstream consumers.
  * Report     : pipeline_execution_report.txt is ALWAYS written (in a finally
                 block), including on failure, with step timings and file checksums.
  * Exit code  : 0 on success, 1 on failure - so a scheduler can alert on it.

Usage
    python pipeline.py                                   # defaults
    python pipeline.py --input data/customers_raw.csv --output-dir output
    python pipeline.py --ref-date 2026-12-02             # reproducible age/future checks
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import os
import platform
import sys
import tempfile
import time
import traceback
from dataclasses import dataclass, field
from datetime import date, datetime
from io import StringIO
from pathlib import Path
from typing import Any, Callable

import pandas as pd

import cleaning
import masking
import pii_detection
import profiling
import validator
from config import EXPECTED_COLUMNS
from utils import PipelineError, banner, load_raw, section, write_text

log = logging.getLogger("pipeline")


# ---------------------------------------------------------------------------
# Step bookkeeping
# ---------------------------------------------------------------------------
@dataclass
class StepResult:
    name: str
    critical: bool
    status: str = "PENDING"      # SUCCESS | FAILED | SKIPPED
    seconds: float = 0.0
    details: list[str] = field(default_factory=list)
    error: str = ""


class QualityGateError(PipelineError):
    """Raised when data fails a check that must pass before publishing."""


@dataclass
class PipelineContext:
    input_path: Path
    output_dir: Path
    ref_date: date
    steps: list[StepResult] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
    outputs: list[Path] = field(default_factory=list)
    aborted: bool = False

    def run_step(self, name: str, fn: Callable[[StepResult], None], critical: bool = True):
        step = StepResult(name, critical)
        self.steps.append(step)
        if self.aborted:
            step.status = "SKIPPED"
            step.details.append("skipped because an earlier critical step failed")
            log.warning("SKIP  %s", name)
            return
        log.info("START %s", name)
        t0 = time.perf_counter()
        try:
            fn(step)
            step.status = "SUCCESS"
        except Exception as exc:  # noqa: BLE001 - we deliberately catch everything here
            step.status = "FAILED"
            step.error = f"{type(exc).__name__}: {exc}"
            log.error("FAIL  %s - %s", name, step.error)
            log.debug(traceback.format_exc())
            if critical:
                self.aborted = True
        finally:
            step.seconds = time.perf_counter() - t0
        if step.status == "SUCCESS":
            log.info("DONE  %s (%.2fs) %s", name, step.seconds, "; ".join(step.details))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def atomic_write_csv(df: pd.DataFrame, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    os.close(fd)
    try:
        df.to_csv(tmp, index=False)
        os.chmod(tmp, 0o644)   # mkstemp creates 0600; downstream readers need access
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return path


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def setup_logging(output_dir: Path, level: str) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    log_path = output_dir / "pipeline.log"
    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s")
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(logging.DEBUG)
    fh = logging.FileHandler(log_path, mode="w", encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(getattr(logging, level.upper(), logging.INFO))
    ch.setFormatter(fmt)
    root.addHandler(fh)
    root.addHandler(ch)
    return log_path


# ---------------------------------------------------------------------------
# Pipeline steps
# ---------------------------------------------------------------------------
def build_steps(ctx: PipelineContext):
    d, out = ctx.data, ctx.output_dir

    def load(step):
        df = load_raw(ctx.input_path)
        d["raw"] = df
        step.details.append(f"{len(df)} rows x {len(df.columns)} columns; schema OK")

    def profile(step):
        p = profiling.profile(d["raw"], ctx.input_path, ctx.ref_date)
        ctx.outputs.append(write_text(out / "data_quality_report.txt",
                                      profiling.render_report(p, ctx.input_path)))
        d["profile"] = p
        affected = len({i for v in p["issues"].values() for i in v})
        step.details.append(f"{len(p['issues'])} issue types; {affected} records affected")

    def validate_raw(step):
        res = validator.validate(d["raw"], label=f"{ctx.input_path.name} (raw)", ref_date=ctx.ref_date)
        ctx.outputs.append(write_text(out / "validation_results.txt", validator.render_report(res)))
        d["pre"] = res
        step.details.append(f"{len(res.errors)} errors, {len(res.warnings)} warnings, "
                            f"{len(res.rows_with_errors)} rows failing")

    def clean(step):
        cleaned, change_log = cleaning.clean(d["raw"], ctx.ref_date)
        if len(cleaned) == 0:
            raise QualityGateError("cleaning removed every row")
        d["cleaned"], d["change_log"] = cleaned, change_log
        step.details.append(f"{len(change_log)} changes; {len(cleaned)} rows kept")

    def validate_clean(step):
        res = validator.validate(d["cleaned"][EXPECTED_COLUMNS].astype(str), label="cleaned",
                                 nullable=cleaning.NULLABLE_AFTER_CLEANING, ref_date=ctx.ref_date)
        uncovered = cleaning.unflagged_nulls(d["cleaned"])
        d["post"], d["uncovered"] = res, uncovered
        step.details.append(f"{len(res.errors)} errors, {len(res.warnings)} warnings")
        if res.errors:
            raise QualityGateError(f"cleaned data still has {len(res.errors)} validation errors")
        if uncovered:
            raise QualityGateError(f"{len(uncovered)} blank values have no dq_flag")
        step.details.append("quality gate PASSED")

    def detect(step):
        r = pii_detection.detect(d["raw"])
        ctx.outputs.append(write_text(out / "pii_detection_report.txt", pii_detection.render_report(r)))
        d["pii"] = r
        step.details.append(f"{r['pii_cells']} PII values; {r['tier_counts']['CRITICAL']} critical-risk records")

    def mask(step):
        cleaned = d["cleaned"].astype(str).replace("nan", "")
        masked = masking.mask(cleaned)
        leaks = masking.verify(masked)
        d["cleaned_str"], d["masked"], d["leaks"] = cleaned, masked, leaks
        d["reid"] = masking.reid_risk(cleaned, masked)
        if sum(leaks.values()):
            raise QualityGateError(f"masked output leaks PII: {leaks}")
        step.details.append(f"{len(masked)} rows masked; leak check PASSED")

    def save(step):
        ctx.outputs.append(atomic_write_csv(d["cleaned"], out / "customers_cleaned.csv"))
        ctx.outputs.append(atomic_write_csv(d["masked"], out / "customers_masked.csv"))
        ctx.outputs.append(write_text(out / "cleaning_log.txt", cleaning.render_log(
            d["raw"], d["cleaned"], d["change_log"], d["pre"], d["post"], d["uncovered"])))
        ctx.outputs.append(write_text(out / "masked_sample.txt", masking.render_sample(
            d["cleaned_str"], d["masked"], d["leaks"], d["reid"])))
        step.details.append("4 files written")

    return [
        ("1. Load raw data", load, True),
        ("2. Profile data quality", profile, False),
        ("3. Validate raw data", validate_raw, False),
        ("4. Clean data", clean, True),
        ("5. Validate cleaned data (quality gate)", validate_clean, True),
        ("6. Detect PII", detect, False),
        ("7. Mask PII (leak gate)", mask, True),
        ("8. Save outputs", save, True),
    ]


# ---------------------------------------------------------------------------
# Execution report
# ---------------------------------------------------------------------------
def render_execution_report(ctx: PipelineContext, started: datetime, total: float,
                            log_path: Path) -> str:
    ok = not ctx.aborted and all(s.status == "SUCCESS" for s in ctx.steps if s.critical)
    soft_fail = [s for s in ctx.steps if s.status == "FAILED" and not s.critical]
    status = "SUCCESS" if ok and not soft_fail else ("SUCCESS WITH WARNINGS" if ok else "FAILED")
    d = ctx.data
    out = StringIO()
    w = lambda s="": out.write(s + "\n")  # noqa: E731

    w(banner("PIPELINE EXECUTION REPORT  -  Part 6: End-to-End Pipeline"))
    w(f"Status          : {status}")
    w(f"Started         : {started:%Y-%m-%d %H:%M:%S}")
    w(f"Duration        : {total:.2f} s")
    w(f"Input           : {ctx.input_path}")
    w(f"Output folder   : {ctx.output_dir}")
    w(f"Reference date  : {ctx.ref_date}")
    w(f"Environment     : Python {platform.python_version()}, pandas {pd.__version__}, {platform.system()}")
    w(f"Log file        : {log_path.name}")

    w(section("FLOW"))
    w("  Load -> Profile -> Validate(raw) -> Clean -> Validate(cleaned) -> Detect PII")
    w("       -> Mask -> Save -> Report")

    w(section("STEPS"))
    w(f"  {'step':<42}{'type':<10}{'status':<9}{'time':>8}")
    for s in ctx.steps:
        w(f"  {s.name:<42}{'critical' if s.critical else 'report':<10}{s.status:<9}{s.seconds:>7.2f}s")
        for det in s.details:
            w(f"  {'':<4}- {det}")
        if s.error:
            w(f"  {'':<4}! {s.error}")
    w(f"  {'9. Write execution report':<42}{'always':<10}{'SUCCESS':<9}")

    if "raw" in d:
        w(section("DATA METRICS"))
        raw_n = len(d["raw"])
        w(f"  Rows in                         : {raw_n}")
        if "cleaned" in d:
            cl = d["cleaned"]
            flagged = int((cl["dq_flags"] != "").sum())
            w(f"  Rows out (cleaned / masked)     : {len(cl)} / {len(d.get('masked', []))}")
            w(f"  Rows dropped                    : {raw_n - len(cl)}")
            w(f"  Changes applied                 : {len(d['change_log'])}")
            w(f"  Rows carrying dq_flags          : {flagged}")
        if "pre" in d:
            pre = d["pre"]
            w(f"  Validation errors  raw          : {len(pre.errors)} in {len(pre.rows_with_errors)} rows "
              f"({len(pre.warnings)} warnings)")
        if "post" in d:
            post = d["post"]
            w(f"  Validation errors  cleaned      : {len(post.errors)} ({len(post.warnings)} warnings)")
        if "pre" in d and "post" in d:
            pr = 100 * (raw_n - len(d['pre'].rows_with_errors)) / raw_n
            po = 100 * (len(d['cleaned']) - len(d['post'].rows_with_errors)) / len(d['cleaned'])
            w(f"  Row pass rate                   : {pr:.1f}% -> {po:.1f}%")
        if "pii" in d:
            w(f"  PII values detected             : {d['pii']['pii_cells']}")
            w(f"  Critical-risk records (raw)     : {d['pii']['tier_counts']['CRITICAL']}")
        if "leaks" in d:
            w(f"  PII leaks in masked output      : {sum(d['leaks'].values())}")

    w(section("QUALITY GATES"))
    gates = [
        ("Schema matches expected columns", "raw" in d),
        ("Cleaned data has 0 validation errors", "post" in d and d["post"].passed),
        ("Every blank value explained by a dq_flag", "uncovered" in d and not d["uncovered"]),
        ("Masked output has 0 PII leaks", "leaks" in d and sum(d["leaks"].values()) == 0),
    ]
    for g, passed in gates:
        w(f"  [{'PASS' if passed else 'FAIL'}] {g}")

    w(section("OUTPUT FILES"))
    for p in ctx.outputs:
        if p.exists():
            rows = ""
            if p.suffix == ".csv":
                with open(p, encoding="utf-8") as fh:
                    rows = f"{sum(1 for _ in fh) - 1} rows"
            w(f"  {p.name:<30}{p.stat().st_size:>9,} bytes  sha256:{sha256(p)}  {rows}")
    w(f"  {'pipeline_execution_report.txt':<30}(this file)")
    w(f"  {log_path.name:<30}(detailed log)")

    w(section("ERROR HANDLING"))
    w("  - FileNotFoundError / CSV parse errors / SchemaError are raised by the Load step")
    w("    and stop the run (nothing downstream can work without valid input).")
    w("  - Report-only steps (profile, raw validation, PII detection) may fail without")
    w("    stopping the run; the failure is recorded here and the status becomes")
    w("    'SUCCESS WITH WARNINGS'.")
    w("  - QualityGateError stops the run before anything is published if cleaned data")
    w("    is still invalid or the masked file leaks PII.")
    w("  - This report is written in a 'finally' block, so it exists even on failure;")
    w("    the process exit code (0/1) lets a scheduler alert on failure.")
    return out.getvalue()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def run_pipeline(input_path: str | Path, output_dir: str | Path, ref_date: date | None = None,
                 log_level: str = "INFO") -> PipelineContext:
    output_dir = Path(output_dir)
    log_path = setup_logging(output_dir, log_level)
    ctx = PipelineContext(Path(input_path), output_dir, ref_date or date.today())
    started, t0 = datetime.now(), time.perf_counter()
    log.info("Pipeline started: input=%s output=%s ref_date=%s", input_path, output_dir, ctx.ref_date)
    try:
        for name, fn, critical in build_steps(ctx):
            ctx.run_step(name, fn, critical)
    finally:
        report = output_dir / "pipeline_execution_report.txt"
        try:
            write_text(report, render_execution_report(ctx, started, time.perf_counter() - t0, log_path))
            log.info("Execution report written to %s", report)
        except Exception:  # noqa: BLE001
            log.exception("Could not write execution report")
    log.info("Pipeline finished: %s", "FAILED" if ctx.aborted else "SUCCESS")
    for h in list(logging.getLogger().handlers):   # release pipeline.log (needed on Windows)
        h.close()
        logging.getLogger().removeHandler(h)
    return ctx


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PII detection & data quality pipeline")
    ap.add_argument("--input", default="data/customers_raw.csv")
    ap.add_argument("--output-dir", default="output")
    ap.add_argument("--ref-date", type=date.fromisoformat, default=None,
                    help="date used for age / future-date checks (default: today)")
    ap.add_argument("--log-level", default="INFO")
    args = ap.parse_args(argv)
    ctx = run_pipeline(args.input, args.output_dir, args.ref_date, args.log_level)
    return 1 if ctx.aborted else 0


if __name__ == "__main__":
    sys.exit(main())
