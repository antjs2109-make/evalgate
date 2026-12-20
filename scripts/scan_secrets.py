#!/usr/bin/env python3
"""Secret / credential / personal-data scan for the EvalGate repository.

Fails (exit 1) on any of:
  * real credential shapes (AWS, GitHub, OpenAI, Google, Slack, private keys, Bearer tokens)
  * the owner's real identifiers (name, handle, mail, phone fragments)
  * e-mail addresses outside the reserved example domains
  * Korean phone numbers / resident numbers / card numbers outside the synthetic fixture allow-list

Run from the repository root:  python3 scripts/scan_secrets.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", "runs", "dist", "build", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "src/evalgate/resources", "node_modules"}
SKIP_SUFFIX = {".png", ".jpg", ".whl", ".pyc", ".db", ".sqlite", ".gz", ".zip", ".pdf"}

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("aws_access_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("github_token", re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}")),
    ("openai_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}")),
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z_-]{35}")),
    ("slack_token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("private_key_block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("literal_bearer", re.compile(r"Bearer\s+[A-Za-z0-9._-]{25,}")),
    ("fi_api_key_assignment", re.compile(r"FI_API_KEY\s*=\s*[\"']?[A-Za-z0-9_-]{12,}")),
    ("fi_secret_key_assignment", re.compile(r"FI_SECRET_KEY\s*=\s*[\"']?[A-Za-z0-9_-]{12,}")),
]

# The owner's real identifiers are never stored in the repository. They live in a
# local, git-ignored watchlist (runs/owner-watchlist.json) that this scanner reads
# when present; generic e-mail/phone/RRN/card rules always run regardless.
WATCHLIST_PATH = ROOT / "runs" / "owner-watchlist.json"


def load_watchlist() -> list[str]:
    if WATCHLIST_PATH.is_file():
        data = json.loads(WATCHLIST_PATH.read_text(encoding="utf-8"))
        return [str(item) for item in data.get("identifiers", [])]
    return []


EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?<!\d)0?1[016789][-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)")
RRN_RE = re.compile(r"(?<!\d)\d{6}[-–]\d{7}(?!\d)")
CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")

ALLOWED_EMAIL_DOMAINS = (".example", "example.com", "example.org", "example.net", "localhost")
ALLOWED_PHONES = {"010-2847-1936", "010-3162-4478", "010-9274-6105"}
ALLOWED_RRNS = {"900101-1234567"}
ALLOWED_CARDS = {"4242 4242 4242 4242", "4242424242424242"}


def luhn_valid(digits: str) -> bool:
    total = 0
    parity = len(digits) % 2
    for i, ch in enumerate(digits):
        n = int(ch)
        if i % 2 == parity:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def iter_files() -> list[Path]:
    files: list[Path] = []
    skip_prefixes = {ROOT / d for d in SKIP_DIRS}
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file() or path.suffix.lower() in SKIP_SUFFIX:
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(ROOT).parts):
            continue
        if any(str(path).startswith(str(p) + "/") or path == p for p in skip_prefixes):
            continue
        files.append(path)
    return files


def scan() -> list[dict[str, str | int]]:
    findings: list[dict[str, str | int]] = []
    watchlist = load_watchlist()
    for path in iter_files():
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        rel = str(path.relative_to(ROOT))
        for lineno, line in enumerate(text.splitlines(), start=1):
            for name, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    findings.append({"file": rel, "line": lineno, "kind": f"secret:{name}", "match": pattern.search(line).group(0)[:12] + "…"})  # type: ignore[union-attr]
            for ident in watchlist:
                if ident.lower() in line.lower():
                    findings.append({"file": rel, "line": lineno, "kind": "pii:owner_identifier", "match": "<redacted>"})
            for m in EMAIL_RE.finditer(line):
                email = m.group(0)
                if not email.lower().endswith(ALLOWED_EMAIL_DOMAINS):
                    findings.append({"file": rel, "line": lineno, "kind": "pii:email", "match": email})
            for m in PHONE_RE.finditer(line):
                phone = m.group(0)
                if phone not in ALLOWED_PHONES:
                    findings.append({"file": rel, "line": lineno, "kind": "pii:phone", "match": phone})
            for m in RRN_RE.finditer(line):
                if m.group(0) not in ALLOWED_RRNS:
                    findings.append({"file": rel, "line": lineno, "kind": "pii:rrn", "match": m.group(0)})
            for m in CARD_RE.finditer(line):
                raw = m.group(0).strip()
                digits = re.sub(r"\D", "", raw)
                if 13 <= len(digits) <= 19 and luhn_valid(digits) and raw not in ALLOWED_CARDS:
                    findings.append({"file": rel, "line": lineno, "kind": "pii:card", "match": raw})
    return findings


def main() -> int:
    files = iter_files()
    watchlist = load_watchlist()
    findings = scan()
    report = {
        "files_scanned": len(files),
        "owner_watchlist_entries": len(watchlist),
        "secret_findings": sum(1 for f in findings if str(f["kind"]).startswith("secret:")),
        "pii_findings": sum(1 for f in findings if str(f["kind"]).startswith("pii:")),
        "findings": findings,
    }
    out = ROOT / "runs" / "scan-report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"scanned {len(files)} files — secret findings: {report['secret_findings']}, pii findings: {report['pii_findings']}")
    for f in findings[:40]:
        print(f"  {f['file']}:{f['line']} [{f['kind']}] {f['match']}")
    print(f"report: {out}")
    return 0 if not findings else 1


if __name__ == "__main__":
    sys.exit(main())
