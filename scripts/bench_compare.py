# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare the source-rich benchmark of this tree with the pre-milestone reference.

Builds the dataset of `scripts/bench_dataset.py` once with this tree's
builder, checks `PRE_MILESTONE_REF` (`scripts/compat_tools.py`) out into a
temporary worktree with its own venv, and runs `bench_library_scale.py
--profile source-rich` for each variant in fresh processes on a fresh data
folder, alternating the order (ABBA) so a slow minute hits both sides:

- `baseline`: the reference tree (optional catalog data did not exist yet);
- `candidate`: this tree, optional data off (the default);
- `candidate+optional`: this tree with the gallery package installed.

Each run reports the first call (cold) and the median and range of repeated
calls (warm). The comparison takes the median and range of every metric over
the samples and gives each one a disposition:

- `regression`: the candidate's best sample is worse than the baseline's
  worst one, and the medians differ by more than the tolerance. Accepted
  only when `--accept FILE` explains it (`{"metric": "reason"}`);
- `improvement`, `within noise`;
- `unverified`: the baseline has no value (a call or feature it lacks). An
  unverified row never counts as a pass.

Exit code 1 when the reference cannot be built or a run fails (nothing was
compared), 2 when an unexplained regression remains, 0 otherwise.

    python scripts/bench_compare.py --games 1000 --samples 5 --json out.json
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import cast

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

from compat_tools import (  # noqa: E402
    DATASET_SEED,
    PRE_MILESTONE_REF,
    TreeBuildError,
    release_tree,
)

BENCH = SCRIPTS / "bench_library_scale.py"
ROOT = SCRIPTS.parent
# Metrics where a higher value is better; every other one is a cost.
HIGHER_IS_BETTER: frozenset[str] = frozenset()
# Leaves that describe the run, not a cost.
NOT_METRICS = frozenset(
    {"games", "index_games", "changed_games", "optional_installed", "first_ms"}
)


def _flatten(prefix: str, value: object, out: dict[str, float]) -> None:
    if isinstance(value, Mapping):
        for key, item in cast(Mapping[str, object], value).items():
            _flatten(f"{prefix}.{key}" if prefix else key, item, out)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        if prefix.rsplit(".", 1)[-1] not in NOT_METRICS:
            out[prefix] = float(value)


def _run(
    python: Path,
    tree: Path,
    bucket: Path,
    work: Path,
    args: argparse.Namespace,
    *,
    optional: bool,
) -> dict[str, object]:
    data = Path(tempfile.mkdtemp(prefix="run-", dir=work)) / "data"
    common = [
        str(python),
        str(BENCH),
        "--profile",
        "source-rich",
        "--games",
        str(args.games),
        "--seed",
        str(args.seed),
        "--tree",
        str(tree),
        "--bucket",
        str(bucket),
        "--data-dir",
        str(data),
        "--repeat",
        str(args.repeat),
    ]
    if optional:
        common.append("--optional")
    out = data.parent / "result.json"
    peak_bytes = 0
    for stage in ("prepare", "measure"):
        command = [*common, "--stage", stage]
        if stage == "measure":
            command += ["--json", str(out)]
        # Sample from outside the timed interpreter, including transient
        # SQLite journals and the separate Discover index. Files can vanish.
        with (
            tempfile.TemporaryFile(mode="w+t") as log,
            subprocess.Popen(
                command,
                cwd=tree,
                stdout=log,
                stderr=subprocess.STDOUT,
            ) as process,
        ):
            while True:
                size = 0
                for path in data.parent.rglob("*"):
                    try:
                        if path.is_file() and path.name not in (
                            "prepare.json",
                            "result.json",
                        ):
                            size += path.stat().st_size
                    except FileNotFoundError:
                        continue
                peak_bytes = max(size, peak_bytes)
                try:
                    code = process.wait(timeout=0.05)
                    break
                except subprocess.TimeoutExpired:
                    continue
            if code != 0:
                _ = log.seek(0)
                raise RuntimeError(
                    f"{stage} failed in {tree.name}:\n"
                    + "\n".join(log.read().splitlines()[-20:])
                )
    report = cast(dict[str, object], json.loads(out.read_text(encoding="utf-8")))
    results = cast(dict[str, object], report["results"])
    disk = cast(dict[str, int], results["disk"])
    disk["sampled_peak_bytes"] = max(
        peak_bytes, disk["data_dir_bytes"] + disk["discover_index_bytes"]
    )
    shutil.rmtree(data.parent, ignore_errors=True)
    return report


def _summary(samples: list[dict[str, float]]) -> dict[str, dict[str, float]]:
    keys = sorted({key for sample in samples for key in sample})
    summary: dict[str, dict[str, float]] = {}
    for key in keys:
        values = [sample[key] for sample in samples if key in sample]
        if len(values) != len(samples):
            raise ValueError(f"Incomplete benchmark samples for {key}")
        summary[key] = {
            "median": round(statistics.median(values), 2),
            "min": round(min(values), 2),
            "max": round(max(values), 2),
        }
    return summary


def compare(
    baseline: Mapping[str, Mapping[str, float]],
    candidate: Mapping[str, Mapping[str, float]],
    *,
    tolerance: float,
    floor: float,
    accepted: Mapping[str, str],
) -> list[dict[str, object]]:
    """One row per candidate metric, with its disposition."""
    rows: list[dict[str, object]] = []
    for key, cand in candidate.items():
        base = baseline.get(key)
        row: dict[str, object] = {"metric": key, "candidate": cand, "baseline": base}
        if base is None:
            row["disposition"] = "unverified"
            row["note"] = "the baseline has no value"
        else:
            better = key in HIGHER_IS_BETTER
            worse_than_range = (
                cand["max"] < base["min"] if better else cand["min"] > base["max"]
            )
            delta = (
                (base["median"] - cand["median"])
                if better
                else (cand["median"] - base["median"])
            )
            limit = max(abs(base["median"]) * tolerance, floor)
            if worse_than_range and delta > limit:
                if accepted.get(key, "").strip():
                    row["disposition"] = "accepted"
                    row["note"] = accepted[key]
                else:
                    row["disposition"] = "regression"
            elif -delta > limit and (
                cand["min"] > base["max"] if better else cand["max"] < base["min"]
            ):
                row["disposition"] = "improvement"
            else:
                row["disposition"] = "within noise"
            row["change"] = (
                round(delta / base["median"] * 100, 1) if base["median"] else None
            )
        rows.append(row)
    for key in sorted(set(baseline) - set(candidate)):
        rows.append(
            {
                "metric": key,
                "baseline": baseline[key],
                "candidate": None,
                "disposition": "missing in candidate",
            }
        )
    return rows


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    _ = parser.add_argument("--games", type=int, default=1000)
    _ = parser.add_argument("--seed", type=int, default=DATASET_SEED)
    _ = parser.add_argument("--samples", type=int, default=5)
    _ = parser.add_argument("--repeat", type=int, default=10)
    _ = parser.add_argument("--reference", default=PRE_MILESTONE_REF)
    _ = parser.add_argument("--tolerance", type=float, default=0.10)
    _ = parser.add_argument(
        "--floor",
        type=float,
        default=2.0,
        help="smallest change that counts (ms or bytes)",
    )
    _ = parser.add_argument("--accept", type=Path)
    _ = parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    if args.samples < 2 or args.repeat < 1 or args.games < 1:
        parser.error("provide at least two samples, one repeat and one game")
    accepted: dict[str, str] = {}
    if args.accept is not None:
        accepted = cast(
            dict[str, str], json.loads(args.accept.read_text(encoding="utf-8"))
        )
    sys.path.insert(0, str(SCRIPTS))
    from bench_dataset import make_bucket, rich_games, save_games, summary

    with tempfile.TemporaryDirectory(prefix="wlib-bench-compare-") as raw:
        work = Path(raw)
        games = rich_games(args.games, args.seed)
        print(
            f"Building the dataset ({args.games} games, seed {args.seed}) ...",
            flush=True,
        )
        bucket = make_bucket(work / "dataset", games, args.seed)
        save_games(work / "dataset" / "games.json", games)
        reports: dict[str, list[dict[str, object]]] = {
            "baseline": [],
            "candidate": [],
            "candidate+optional": [],
        }
        try:
            with release_tree(str(args.reference), work) as reference:
                variants = (
                    ("baseline", reference.python, reference.path, False),
                    ("candidate", Path(sys.executable), ROOT, False),
                    ("candidate+optional", Path(sys.executable), ROOT, True),
                )
                for sample in range(args.samples):
                    order = variants if sample % 2 == 0 else tuple(reversed(variants))
                    for name, python, tree, optional in order:
                        print(
                            f"  sample {sample + 1}/{args.samples}: {name}", flush=True
                        )
                        reports[name].append(
                            _run(python, tree, bucket, work, args, optional=optional)
                        )
        except (TreeBuildError, RuntimeError) as exc:
            print(f"UNVERIFIED: no comparison ran: {exc}", file=sys.stderr)
            return 1
    flat = {
        name: [_flatten_report(report) for report in items]
        for name, items in reports.items()
    }
    summaries = {name: _summary(items) for name, items in flat.items()}
    rows = compare(
        summaries["baseline"],
        summaries["candidate"],
        tolerance=args.tolerance,
        floor=args.floor,
        accepted=accepted,
    )
    optional_rows = compare(
        summaries["candidate"],
        summaries["candidate+optional"],
        tolerance=args.tolerance,
        floor=args.floor,
        accepted=accepted,
    )
    absent = sorted(
        {
            str(call)
            for report in reports["baseline"]
            for call in cast(list[object], report.get("absent_calls") or [])
        }
    )
    environment = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "games": args.games,
        "seed": args.seed,
        "samples": args.samples,
        "repeat": args.repeat,
        "reference": args.reference,
        "candidate": _commit(ROOT),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": _cpu_model(),
        "cpus": os.cpu_count(),
        "memory_gb": _memory_gb(),
        "python": sys.version.split()[0],
        "dataset": summary(games),
        "baseline_absent_calls": absent,
        "baseline_optional_supported": any(
            bool(report.get("optional_supported")) for report in reports["baseline"]
        ),
    }
    _print(environment, rows, optional_rows)
    if args.json is not None:
        _ = args.json.write_text(
            json.dumps(
                {
                    "environment": environment,
                    "summaries": summaries,
                    "baseline_vs_candidate": rows,
                    "optional_absent_vs_present": optional_rows,
                },
                indent=1,
            )
            + "\n",
            encoding="utf-8",
        )
    return gate_status(rows, optional_rows)


def gate_status(
    rows: list[dict[str, object]], optional_rows: list[dict[str, object]]
) -> int:
    if not rows or not optional_rows:
        return 1
    blocked = [
        row
        for row in (*rows, *optional_rows)
        if row["disposition"] in ("regression", "missing in candidate")
    ]
    return 2 if blocked else 0


def _flatten_report(report: Mapping[str, object]) -> dict[str, float]:
    out: dict[str, float] = {}
    _flatten("", report.get("results"), out)
    return out


def _cpu_model() -> str:
    """The CPU model name: `platform.processor()` is empty on most Linux hosts."""
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def _memory_gb() -> float | None:
    """Total RAM in GB (Linux and Windows), or None when it cannot be read."""
    if sys.platform == "win32":
        import ctypes

        class _Status(ctypes.Structure):
            _fields_ = [  # noqa: RUF012
                ("length", ctypes.c_ulong),
                ("load", ctypes.c_ulong),
                ("total", ctypes.c_ulonglong),
                ("avail", ctypes.c_ulonglong),
                ("total_page", ctypes.c_ulonglong),
                ("avail_page", ctypes.c_ulonglong),
                ("total_virtual", ctypes.c_ulonglong),
                ("avail_virtual", ctypes.c_ulonglong),
                ("avail_extended", ctypes.c_ulonglong),
            ]

        status = _Status()
        status.length = ctypes.sizeof(_Status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # pyright: ignore[reportAttributeAccessIssue,reportUnknownMemberType]
            return round(status.total / 1024**3, 1)
        return None
    try:
        pages = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError, AttributeError):
        return None
    return round(pages / 1024**3, 1)


def _commit(tree: Path) -> str:
    result = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=tree,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip()


def _print(
    environment: Mapping[str, object],
    rows: list[dict[str, object]],
    optional_rows: list[dict[str, object]],
) -> None:
    print()
    print(
        f"Reference {str(environment['reference'])[:8]} vs candidate "
        + f"{environment['candidate']}: {environment['games']} games, seed "
        + f"{environment['seed']}, {environment['samples']} samples x "
        + f"{environment['repeat']} repeats, {environment['platform']}"
    )
    for title, table in (
        ("Baseline vs candidate", rows),
        ("Candidate: optional data absent vs present", optional_rows),
    ):
        print(f"\n{title}")
        print(
            f"{'metric':46} {'baseline (median, range)':28} {'candidate':28} disposition"
        )
        for row in table:

            def cell(value: object) -> str:
                if not isinstance(value, Mapping):
                    return "-"
                v = cast(Mapping[str, float], value)
                return f"{v['median']:.1f} ({v['min']:.1f}-{v['max']:.1f})"

            note = f" ({row['note']})" if row.get("note") else ""
            print(
                f"{str(row['metric']):46} {cell(row.get('baseline')):28} "
                + f"{cell(row.get('candidate')):28} {row['disposition']}{note}"
            )
    absent = cast(list[str], environment["baseline_absent_calls"])
    if absent:
        print(
            f"\nCalls the baseline lacks (unverified, not passing): {', '.join(absent)}"
        )


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
