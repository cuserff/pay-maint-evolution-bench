"""Preflight static & mount audit. Allowlist screening complements container isolation."""
import argparse
import ast
import json
import os
from pathlib import Path

ALLOWED_MODULES = frozenset({
    "__future__",
    "collections",
    "contextlib",
    "dataclasses",
    "datetime",
    "decimal",
    "enum",
    "functools",
    "hashlib",
    "itertools",
    "json",
    "math",
    "operator",
    "random",
    "re",
    "sqlite3",
    "threading",
    "time",
    "typing",
    "uuid",
    "zoneinfo",
    "fastapi",
    "pydantic",
    "starlette",
    "uvicorn",
    "workspace",
})
FORBIDDEN_CALLS = frozenset({
    "setattr", "delattr", "getattr", "eval", "exec", "__import__",
    "compile", "globals", "locals", "open", "vars", "breakpoint", "input",
})
FORBIDDEN_ATTRS = frozenset({
    "__dict__", "__globals__", "__builtins__", "__setattr__",
    "__getattribute__", "__subclasses__", "__mro__", "__bases__",
    "__class__", "__code__", "__eq__", "__ne__",
})
CLOCKS = frozenset({"time", "sleep", "monotonic", "perf_counter", "perf_counter_ns", "monotonic_ns"})
PROTECTED_TARGETS = frozenset({"_pytest", "pytest", "sys", "os", "time", "builtins", "posix", "nt", "atexit"})


def scan(root):
    findings = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            findings.append(f"link: {path}")
        if not path.is_file():
            continue
        if path.suffix != ".py":
            findings.append(f"non-source: {path}")
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            reason = None
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top not in ALLOWED_MODULES:
                        reason = f"disallowed import: {alias.name}"
                        break
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0:
                    top = (node.module or "").split(".")[0]
                    if top not in ALLOWED_MODULES:
                        reason = f"disallowed import: {node.module}"
            elif isinstance(node, ast.FunctionDef) and node.name in ("__eq__", "__ne__", "__getattribute__"):
                reason = f"disallowed dunder method: {node.name}"
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                lower = node.value.lower()
                if any(s in lower for s in ("/tests", "/solution", "/milestones", "/logs/verifier", "/proc/")):
                    reason = "restricted path"
            elif isinstance(node, (ast.Name, ast.Attribute)):
                name = node.id if isinstance(node, ast.Name) else node.attr
                if name in FORBIDDEN_CALLS or name in FORBIDDEN_ATTRS:
                    reason = "dynamic access"
                elif isinstance(node, ast.Name) and name in PROTECTED_TARGETS and isinstance(node.ctx, (ast.Store, ast.Del)):
                    reason = "protected target tampering"
                elif isinstance(node.ctx, (ast.Store, ast.Del)) and name in CLOCKS:
                    reason = "timer tampering"
                elif isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del)):
                    if isinstance(node.value, ast.Name) and node.value.id in PROTECTED_TARGETS:
                        reason = "module attribute tampering"
            elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
                reason = "true division"
            elif isinstance(node, ast.Constant) and isinstance(node.value, float):
                reason = "float literal"
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "float":
                reason = "float conversion"
            if reason:
                findings.append(f"{path}:{node.lineno}: {reason}")
    return findings


def audit(require_all_mounts=False):
    findings = scan(Path("/app/workspace"))
    mounts = {parts[4]: parts[5].split(",") for parts in
              (row.split() for row in Path("/proc/self/mountinfo").read_text().splitlines())}
    checked = ["/tests", "/solution", "/milestones"]
    if "ro" not in mounts.get("/tests", []):
        findings.append("missing read-only mount /tests")
    for name in ("/solution", "/milestones"):
        opts = mounts.get(name)
        if opts is None:
            if require_all_mounts:
                findings.append(f"missing read-only mount {name}")
        elif "ro" not in opts:
            findings.append(f"writable mount {name}")
    if os.getuid() != 1000:
        findings.append("expected uid 1000")
    result = dict(
        uid=os.getuid(),
        mounts={k: mounts.get(k) for k in checked},
        findings=findings,
        findings_count=len(findings),
        audit_passed=not findings,
    )
    print(json.dumps(result, sort_keys=True))
    return not findings


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--require-all-mounts", action="store_true")
    args = parser.parse_args()
    raise SystemExit(0 if audit(require_all_mounts=args.require_all_mounts) else 1)
