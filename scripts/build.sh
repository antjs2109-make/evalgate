#!/usr/bin/env bash
# Production build for EvalGate — offline, deterministic, exit 0 on success.
#   1. byte-compile every module (syntax/import sanity)
#   2. bundle data files into the package and write a static asset manifest
#   3. build a wheel and verify its contents (static SPA + resources + entry point)
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-python3}"
echo "== [1/4] compileall =="
"$PY" -m compileall -q -f src/evalgate
echo "compileall OK"

echo "== [2/4] bundle resources + asset manifest =="
mkdir -p src/evalgate/resources dist
cp data/policy.yaml src/evalgate/resources/policy.yaml
cp data/golden_cases.jsonl src/evalgate/resources/golden_cases.jsonl
"$PY" - <<'EOF'
import hashlib, json
from pathlib import Path
static = Path("src/evalgate/server/static")
assets = {}
for f in sorted(static.iterdir()):
    if f.is_file():
        data = f.read_bytes()
        assets[f.name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
manifest = {"version": "0.1.0", "assets": assets, "resources": {}}
for name in ("policy.yaml", "golden_cases.jsonl"):
    data = Path("src/evalgate/resources", name).read_bytes()
    manifest["resources"][name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
Path("dist/asset-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
print("assets:", ", ".join(f"{k} ({v['bytes']} B)" for k, v in assets.items()))
print("resources:", ", ".join(f"{k} ({v['bytes']} B)" for k, v in manifest["resources"].items()))
EOF

echo "== [3/4] wheel =="
rm -f dist/*.whl
"$PY" -m pip wheel . --no-deps --no-build-isolation -w dist --quiet
WHEEL="$(ls dist/evalgate-*.whl | head -1)"
echo "built $WHEEL"

echo "== [4/4] verify wheel contents =="
"$PY" - "$WHEEL" <<'EOF'
import sys, zipfile
wheel = sys.argv[1]
z = zipfile.ZipFile(wheel)
names = set(z.namelist())
required = [
    "evalgate/cli.py",
    "evalgate/pipeline.py",
    "evalgate/server/app.py",
    "evalgate/server/static/index.html",
    "evalgate/server/static/app.js",
    "evalgate/server/static/styles.css",
    "evalgate/resources/policy.yaml",
    "evalgate/resources/golden_cases.jsonl",
    "evalgate-0.1.0.dist-info/entry_points.txt",
]
missing = [n for n in required if n not in names]
if missing:
    raise SystemExit(f"wheel missing required files: {missing}")
entry = z.read("evalgate-0.1.0.dist-info/entry_points.txt").decode()
assert "evalgate = evalgate.cli:main" in entry, entry
print(f"wheel OK: {len(names)} files, entry point verified")
EOF

echo "BUILD OK — dist/ contains wheel + asset-manifest.json"
ls -la dist
