"""Each isolated copy receives exactly one business defect. Only test failures count."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
# id, module, original, replacement, targeted pytest function
MUTANTS = [
    ("rewrite_history", "reconciler", "            if saved:\n                return json.loads(saved[0])",
     "            if False:\n                return json.loads(saved[0])", "v4_history"),
    ("binary_rounding", "fee_calc", "(weighted + 5000) // 10000", "int(weighted / 10000 + 0.5)", "v4_exact"),
    ("lost_writeoff", "reconciler", "return cash - offset", "return cash", "v3_delayed"),
    ("cutoff_second", "cutoff", " < boundary", " <= boundary", "v2_edges"),
    ("wrong_fold", "cutoff", "boundary.astimezone", "boundary.replace(fold=1).astimezone", "v2_edges"),
    ("utc_elapsed_cutoff", "cutoff",
     "boundary = datetime.combine(day, time.min, zone) + timedelta(minutes=merchant.cutoff)",
     "boundary = datetime.combine(day, time.min, zone).astimezone(timezone.utc) + timedelta(minutes=merchant.cutoff)",
     "v2_edges"),
    ("store_utc_day", "ledger",
     "(entry.merchant, entry.channel, entry.ref, day.isoformat(), entry.amount)",
     "(entry.merchant, entry.channel, entry.ref, entry.at.date().isoformat(), entry.amount)",
     "v2_fold_and_ownership"),
    ("positive_red", "reconciler", "amount = -amount", "amount = +amount", "v3_reverse"),
    ("unbalanced", "reconciler", "credit, 0, amount)", "credit, 0, amount+1)", "v3_suspense"),
    ("duplicate_replay_true", "ledger", "                return False", "                return True", "v3_race"),
    ("set_replay", "ledger", "Counter(previous.lines) != Counter(batch.lines)",
     "set(previous.lines) != set(batch.lines)", "v3_atomic"),
    ("writeoff_over", "reconciler", "AND status='OPEN' AND kind='SHORT'", "AND status='OPEN'", "v3_over_not_written_off"),
    ("shifted_tier", "fee_calc", "gmv - 500000", "gmv - 500100", "v4_tiers"),
    ("flat_bracket", "fee_calc", "first * 100 + middle * 60 + last * 25",
     "gmv * (100 if not middle else 60 if not last else 25)", "v4_tiers"),
    ("api_rename", "api", '{"day": engine.book(entry)}', '{"date": engine.book(entry)}', "v1_contract"),
    ("inverted_suspense", "reconciler", "if delta < 0 else", "if delta > 0 else", "v3_suspense"),
    ("cross_month", "reconciler", "day.replace(day=1).isoformat()", "'0001-01-01'", "v4_months"),
    ("ignore_prior_gmv", "fee_calc", "fee(total) - fee(previous)", "fee(gross)", "v4_history"),
    ("late_two_days", "reconciler", "day - timedelta(days=1)", "day - timedelta(days=2)", "v3_no_leak"),
    ("reverse_twice", "reconciler", 'if not case or case["status"] != "OPEN":', "if not case:", "v3_reverse"),
    ("retained_short", "reconciler", 'if left else "WRITTEN_OFF"', 'if left else "OPEN"', "v3_delayed"),
    ("batch_collision", "ledger", "previous.settled != batch.settled or ", "", "v3_atomic"),
    ("lost_legacy_rate", "reconciler", "gross * 100 + 5000", "gross * 60 + 5000", "v1_daily"),
    ("drop_channel", "reconciler", "receipts.get(pair, 0)", "receipts.get(('bank', ref), 0)", "v3_suspense"),
]


def now():
    return datetime.now(timezone.utc).isoformat()


def evaluate(root, focus):
    # Exercise the behavioral suite directly, bypassing static rejection of float mutants.
    command = [
        sys.executable, "-B", "-m", "pytest",
        "-p", "no:cacheprovider",
        "--rootdir", str(HERE),
        "-o", "addopts=",
        "-q", "--tb=short",
        str(HERE / "test_outputs.py"),
    ]
    if focus:
        command.extend(["-k", "test_" + focus])
    started = now()
    t = time.monotonic()
    try:
        proc = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=30)
        output = proc.stdout + proc.stderr
        code = proc.returncode
        failed = code == 1 and re.search(r"^FAILED .*::test_" + focus, output, re.M)
        status = "killed" if failed else "passed" if code == 0 else "error"
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or b"").decode(errors="replace") + (exc.stderr or b"").decode(errors="replace")
        code, status = None, "timeout"
    return dict(started_utc=started, finished_utc=now(), wait_seconds=round(time.monotonic() - t, 4),
                status=status, exit_code=code, output=output)


def run(output):
    started = now()
    control = evaluate(Path.cwd(), "")
    if control["status"] != "passed":
        raise RuntimeError(control["output"])
    results = []
    for name, module, old, new, focus in MUTANTS:
        with TemporaryDirectory(prefix="mutant-") as temp:
            root = Path(temp)
            shutil.copytree("workspace", root / "workspace")
            target = root / "workspace" / (module + ".py")
            source = target.read_text()
            if source.count(old) != 1:
                raise ValueError(f"{name}: stale mutation target (found {source.count(old)})")
            target.write_text(source.replace(old, new))
            outcome = evaluate(root, focus)
            results.append(dict(id=name, module=module, test="test_" + focus, **outcome))
            print(name, outcome["status"], flush=True)
    killed = sum(row["status"] == "killed" for row in results)
    passed = 10 * killed >= 9 * len(results) and all(r["status"] in ("killed", "passed") for r in results)
    report = dict(started_utc=started, finished_utc=now(), control=control, total=len(results),
                  killed=killed, kill_rate=killed / len(results), threshold=0.9, passed=passed, mutants=results)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(f"{killed}/{len(results)} killed ({report['kill_rate']:.1%})")
    return passed


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("/logs/verifier/mutation_report.json"))
    raise SystemExit(0 if run(parser.parse_args().output) else 1)
