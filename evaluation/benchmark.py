"""Evaluate repeated runs using this repository's collector JSONL schema.

A manifest associates each captured trace with its workload, strategy and run.
The evaluator reuses processor.metrics.calculate_metrics so one metric
implementation is shared by manual analysis and benchmark comparisons.
"""

import argparse
import csv
import json
import math
import statistics
from collections import Counter
from pathlib import Path

from processor.metrics import calculate_metrics, infer_trace_duration, load_events

STRATEGIES = ("no_prefetch", "heuristic", "rl")
METRIC_FIELDS = (
    "total_requests",
    "read_requests",
    "write_requests",
    "total_bytes",
    "read_bytes",
    "write_bytes",
    "iops",
    "read_iops",
    "write_iops",
    "throughput_bytes_per_second",
    "average_latency_ms",
    "median_latency_ms",
    "p95_latency_ms",
    "p99_latency_ms",
    "completed_latency_samples",
)
PREFETCH_FIELDS = (
    "prefetch_requests",
    "prefetch_submitted_requests",
    "prefetch_submitted_bytes",
    "prefetch_dry_run_requests",
    "prefetch_rejected_requests",
    "prefetch_error_requests",
    "useful_prefetch_bytes",
    "wasted_prefetch_bytes",
)
REQUIRED_COLUMNS = {"workload", "strategy", "trial", "trace_path"}


def _number(value, field_name, row_number):
    if value is None or str(value).strip() == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(
            f"Manifest row {row_number}: {field_name} must be numeric"
        ) from error
    if not math.isfinite(number) or number <= 0:
        raise ValueError(
            f"Manifest row {row_number}: {field_name} must be a positive finite number"
        )
    return number


def load_manifest(manifest_path):
    """Read and validate a CSV manifest. Paths are relative to the manifest."""
    manifest_path = Path(manifest_path).resolve()
    with manifest_path.open("r", newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        columns = set(reader.fieldnames or [])
        missing = REQUIRED_COLUMNS - columns
        if missing:
            raise ValueError(
                "Manifest is missing required column(s): " + ", ".join(sorted(missing))
            )
        rows = []
        seen = set()
        for row_number, row in enumerate(reader, start=2):
            if not any(str(value or "").strip() for value in row.values()):
                continue
            workload = str(row.get("workload", "")).strip()
            strategy = str(row.get("strategy", "")).strip().lower()
            trial = str(row.get("trial", "")).strip()
            trace_string = str(row.get("trace_path", "")).strip()
            if not workload or not strategy or not trial or not trace_string:
                raise ValueError(
                    f"Manifest row {row_number}: workload, strategy, trial and trace_path are required"
                )
            if strategy not in STRATEGIES:
                raise ValueError(
                    f"Manifest row {row_number}: strategy must be one of {', '.join(STRATEGIES)}"
                )
            trace_path = Path(trace_string)
            if not trace_path.is_absolute():
                trace_path = (manifest_path.parent / trace_path).resolve()
            if not trace_path.is_file():
                raise FileNotFoundError(
                    f"Manifest row {row_number}: trace not found: {trace_path}"
                )
            duration = _number(row.get("duration_seconds"), "duration_seconds", row_number)
            prefetch_path = None
            prefetch_string = str(row.get("prefetch_log_path", "") or "").strip()
            if prefetch_string:
                prefetch_path = Path(prefetch_string)
                if not prefetch_path.is_absolute():
                    prefetch_path = (manifest_path.parent / prefetch_path).resolve()
                if not prefetch_path.is_file():
                    raise FileNotFoundError(
                        f"Manifest row {row_number}: prefetch log not found: {prefetch_path}"
                    )
            key = (workload, strategy, trial)
            if key in seen:
                raise ValueError(
                    f"Manifest row {row_number}: duplicate workload/strategy/trial {key}"
                )
            seen.add(key)
            rows.append({
                "workload": workload,
                "strategy": strategy,
                "trial": trial,
                "trace_path": trace_path,
                "duration_seconds": duration,
                "prefetch_log_path": prefetch_path,
            })
    if not rows:
        raise ValueError("Manifest contains no experiment rows")
    return rows


def load_prefetch_metrics(path):
    """Summarize the executor JSONL log, if provided.

    Expected fields follow docs/event_schema.md section 4.5. This intentionally
    reports submitted work separately from useful prefetching: submission is
    not evidence that data was consumed or that latency improved.
    Optional `useful_bytes` and `wasted_bytes` fields are included only if the
    executor/instrumentation layer explicitly records those outcomes.
    """
    if path is None:
        return {field: None for field in PREFETCH_FIELDS}

    entries = []
    with Path(path).open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(
                    f"Invalid prefetch JSON in {path} at line {line_number}: {error}"
                ) from error
            if not isinstance(entry, dict):
                raise ValueError(
                    f"Expected a JSON object in {path} at line {line_number}"
                )
            entries.append(entry)

    status_counts = Counter(str(entry.get("status", "UNKNOWN")).upper() for entry in entries)
    submitted = [entry for entry in entries if str(entry.get("status", "")).upper() == "SUBMITTED"]
    requested_bytes = 0
    for entry in submitted:
        try:
            requested_bytes += max(0, int(entry.get("length_bytes", 0)))
        except (TypeError, ValueError):
            pass

    def safe_nonnegative_int(value):
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            return 0

    has_useful = bool(entries) and all("useful_bytes" in entry for entry in entries)
    has_wasted = bool(entries) and all("wasted_bytes" in entry for entry in entries)
    useful = sum(safe_nonnegative_int(entry.get("useful_bytes")) for entry in entries) if has_useful else None
    wasted = sum(safe_nonnegative_int(entry.get("wasted_bytes")) for entry in entries) if has_wasted else None

    return {
        "prefetch_requests": len(entries),
        "prefetch_submitted_requests": status_counts["SUBMITTED"],
        "prefetch_submitted_bytes": requested_bytes,
        "prefetch_dry_run_requests": status_counts["DRY_RUN"],
        "prefetch_rejected_requests": status_counts["REJECTED"],
        "prefetch_error_requests": status_counts["ERROR"],
        "useful_prefetch_bytes": useful,
        "wasted_prefetch_bytes": wasted,
    }


def evaluate_rows(manifest_rows):
    """Calculate per-run metrics and strategy summaries."""
    per_run = []
    for item in manifest_rows:
        events = load_events(item["trace_path"])
        duration = item["duration_seconds"]
        duration_source = "manifest_wall_clock"
        if duration is None:
            duration = infer_trace_duration(events)
            duration_source = "trace_span_estimate"
        metrics = calculate_metrics(events, duration)
        prefetch_metrics = load_prefetch_metrics(item["prefetch_log_path"])
        record = {
            "workload": item["workload"],
            "strategy": item["strategy"],
            "trial": item["trial"],
            "trace_path": str(item["trace_path"]),
            "prefetch_log_path": str(item["prefetch_log_path"]) if item["prefetch_log_path"] else "",
            "duration_source": duration_source,
            **metrics,
            **prefetch_metrics,
        }
        per_run.append(record)

    groups = {}
    for row in per_run:
        groups.setdefault((row["workload"], row["strategy"]), []).append(row)

    summary = []
    for (workload, strategy), runs in sorted(groups.items()):
        record = {
            "workload": workload,
            "strategy": strategy,
            "trial_count": len(runs),
        }
        for field in (*METRIC_FIELDS, *PREFETCH_FIELDS):
            values = [row.get(field) for row in runs]
            numeric = [float(value) for value in values if isinstance(value, (int, float)) and math.isfinite(float(value))]
            record[f"mean_{field}"] = statistics.mean(numeric) if numeric else None
            record[f"stddev_{field}"] = statistics.stdev(numeric) if len(numeric) > 1 else (0.0 if numeric else None)
        summary.append(record)

    # Compare each strategy with the same workload's no-prefetch mean.
    baseline_by_workload = {
        row["workload"]: row for row in summary if row["strategy"] == "no_prefetch"
    }
    for row in summary:
        baseline = baseline_by_workload.get(row["workload"])
        row["latency_reduction_vs_no_prefetch_pct"] = None
        row["throughput_change_vs_no_prefetch_pct"] = None
        if baseline:
            base_latency = baseline.get("mean_average_latency_ms")
            current_latency = row.get("mean_average_latency_ms")
            if base_latency not in (None, 0) and current_latency is not None:
                row["latency_reduction_vs_no_prefetch_pct"] = (base_latency - current_latency) / base_latency * 100
            base_throughput = baseline.get("mean_throughput_bytes_per_second")
            current_throughput = row.get("mean_throughput_bytes_per_second")
            if base_throughput not in (None, 0) and current_throughput is not None:
                row["throughput_change_vs_no_prefetch_pct"] = (current_throughput - base_throughput) / base_throughput * 100

    return per_run, summary


def _write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fields = list(dict.fromkeys(key for row in rows for key in row.keys()))
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _create_plots(out_dir, summary):
    """Create comparison plots when matplotlib is installed; otherwise skip."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return ["matplotlib not installed; skipped PNG charts"]

    warnings = []
    strategies = list(STRATEGIES)
    workloads = sorted({row["workload"] for row in summary})
    by_key = {(row["workload"], row["strategy"]): row for row in summary}

    charts = [
        ("mean_average_latency_ms", "Mean observed request latency (ms)", "latency_comparison.png"),
        ("mean_throughput_bytes_per_second", "Mean throughput (bytes/s)", "throughput_comparison.png"),
    ]
    for metric, ylabel, filename in charts:
        valid = any(by_key.get((workload, strategy), {}).get(metric) is not None
                    for workload in workloads for strategy in strategies)
        if not valid:
            warnings.append(f"No values available for {metric}; skipped {filename}")
            continue
        figure, axis = plt.subplots(figsize=(9, 5))
        positions = list(range(len(workloads)))
        width = 0.24
        for index, strategy in enumerate(strategies):
            values = []
            for workload in workloads:
                result = by_key.get((workload, strategy), {})
                value = result.get(metric)
                values.append(float(value) if value is not None else float("nan"))
            offsets = [position + (index - 1) * width for position in positions]
            axis.bar(offsets, values, width=width, label=strategy.replace("_", " "))
        axis.set_xticks(positions)
        axis.set_xticklabels(workloads, rotation=15, ha="right")
        axis.set_ylabel(ylabel)
        axis.set_title(ylabel + " by workload and strategy")
        axis.legend()
        figure.tight_layout()
        figure.savefig(out_dir / filename, dpi=160)
        plt.close(figure)
    return warnings


def run_benchmark(manifest_path, out_dir):
    manifest_rows = load_manifest(manifest_path)
    per_run, summary = evaluate_rows(manifest_rows)
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    _write_csv(out_dir / "per_run_results.csv", per_run)
    _write_csv(out_dir / "summary_results.csv", summary)
    plot_warnings = _create_plots(out_dir, summary)

    warnings = [
        "Block-layer traces cannot alone measure page-cache hits or prove that prefetch bytes were consumed.",
        "Latency percentiles are based only on issue/completion pairs matched by device and starting sector.",
        "Use the manifest duration_seconds field for measured wall-clock duration; trace-span duration is only an estimate.",
    ]
    if not any(row["strategy"] == "no_prefetch" for row in summary):
        warnings.append("No no_prefetch baseline is present; relative baseline comparisons are unavailable.")
    if not any(row["prefetch_log_path"] for row in per_run):
        warnings.append("No executor prefetch logs were supplied; prefetch request counters are unavailable.")
    warnings.extend(plot_warnings)

    report = {
        "manifest": str(Path(manifest_path).resolve()),
        "run_count": len(per_run),
        "summary_count": len(summary),
        "strategies": sorted({row["strategy"] for row in per_run}),
        "workloads": sorted({row["workload"] for row in per_run}),
        "per_run_results": per_run,
        "summary_results": summary,
        "warnings_and_limitations": warnings,
    }
    (out_dir / "benchmark_report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    return report


def main():
    parser = argparse.ArgumentParser(
        description="Compare no-prefetch, heuristic and RL runs from collector JSONL traces."
    )
    parser.add_argument("manifest", help="CSV experiment manifest; paths relative to its directory")
    parser.add_argument("--out-dir", default="results/evaluation",
                        help="Output directory (default: results/evaluation)")
    args = parser.parse_args()
    try:
        report = run_benchmark(args.manifest, args.out_dir)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f"Evaluated {report['run_count']} trace(s) across {len(report['workloads'])} workload(s).")
    print(f"Results written to: {Path(args.out_dir).resolve()}")
    for warning in report["warnings_and_limitations"]:
        print(f"NOTE: {warning}")


if __name__ == "__main__":
    main()
