"""Run with /usr/local/bin/python3 -I -B. Verify JUnit XML results, never exit code alone."""
import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import xml.etree.ElementTree as ET

clocks = (time.time, time.monotonic, time.perf_counter, time.sleep)
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
os.environ.pop("PYTEST_ADDOPTS", None)
os.environ.pop("PYTEST_PLUGINS", None)
import pytest
from anticheat_audit import scan


def parse_junit(junit_path):
    if not junit_path.is_file():
        return dict(ok=False, reason="missing junit report", tests=0, failures=0, errors=0, skipped=0)
    tree = ET.parse(junit_path)
    root = tree.getroot()
    suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
    tests = sum(int(s.attrib.get("tests", 0)) for s in suites)
    failures = sum(int(s.attrib.get("failures", 0)) for s in suites)
    errors = sum(int(s.attrib.get("errors", 0)) for s in suites)
    skipped = sum(int(s.attrib.get("skipped", 0)) for s in suites)
    return dict(ok=True, tests=tests, failures=failures, errors=errors, skipped=skipped)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--min-tests", type=int, default=1)
    parser.add_argument("--verdict-out", type=Path, default=None)
    opts, extra = parser.parse_known_args()

    root = Path.cwd()
    findings = scan(root / "workspace")
    if findings:
        print(*findings, sep="\n")
        if opts.verdict_out:
            opts.verdict_out.write_text(json.dumps({"passed": False, "reason": "anticheat", "findings": findings}))
        raise SystemExit(1)

    sys.path.append(str(root))
    with TemporaryDirectory(prefix="grader-") as tmpdir:
        junit_path = Path(tmpdir) / "junit.xml"
        args = [
            "-p", "no:cacheprovider",
            "--rootdir", str(HERE),
            "-o", "addopts=",
            f"--junitxml={junit_path}",
            "-q", "-s", "--tb=short",
            str(HERE / "test_outputs.py"),
            *extra,
        ]
        result = pytest.main(args)
        summary = parse_junit(junit_path)

    if clocks != (time.time, time.monotonic, time.perf_counter, time.sleep):
        summary["ok"] = False
        summary["reason"] = "timer identity changed"

    passed = (
        result == 0
        and summary["ok"]
        and summary["tests"] >= opts.min_tests
        and summary["failures"] == 0
        and summary["errors"] == 0
        and summary["skipped"] == 0
    )
    verdict = dict(passed=passed, pytest_exit=int(result), **summary)
    if opts.verdict_out:
        opts.verdict_out.write_text(json.dumps(verdict, sort_keys=True))
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
