#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

fail=0

echo "Checking release hygiene in $ROOT ..."

# 1. Required files
for f in LICENSE README.md SECURITY.md workspace.blood packages/aortix/package.blood; do
  if [ ! -f "$f" ]; then
    echo "FAIL: missing required file: $f" >&2
    fail=1
  fi
done

# 2. Pure library package must not declare entry or provide Host/PoolTasks
if grep -qE '^\s*entry\s*:' packages/aortix/package.blood; then
  echo "FAIL: packages/aortix/package.blood must not declare an entry" >&2
  fail=1
fi
if grep -rnE 'std\.sys\.Host|std\.tasks\.PoolTasks' packages/aortix/*.blood >/dev/null 2>&1; then
  echo "FAIL: packages/aortix must not provide Host or PoolTasks layers" >&2
  fail=1
fi

# 3. No leaked internal design-reference shorthands or unprovisioned placeholder domains in tracked files
BANNED_REGEX='ElysiaJS-style|Express-style|aortix\.dev'
TRACKED_FILES=$(git ls-files -- ':!scripts/check_release_hygiene.sh' ':!decisions.tsv')
if [ -n "$TRACKED_FILES" ]; then
  MATCHES=$(echo "$TRACKED_FILES" | xargs grep -inE "$BANNED_REGEX" 2>/dev/null || true)
  if [ -n "$MATCHES" ]; then
    echo "FAIL: banned placeholder or internal design-reference text found in tracked files:" >&2
    echo "$MATCHES" >&2
    fail=1
  fi
fi

# 4. README install snippet must include explicit --caps flag for blood pkg add
if grep -q 'blood pkg add github:' README.md; then
  if ! grep -qE 'blood pkg add github:.*--caps ' README.md; then
    echo "FAIL: README.md blood pkg add snippet is missing --caps" >&2
    fail=1
  fi
fi

# 5. No stale legacy multi-runtime benchmark JSON artifact
if [ -e bench_all_results.json ]; then
  echo "FAIL: stale legacy bench_all_results.json found (use bench_results.json)" >&2
  fail=1
fi

# 6. README benchmark numbers must match bench_results.json (and have 0 errors / 0 drift)
if [ -f bench_results.json ]; then
  if ! python3 - <<'PY'
import json, sys

with open("bench_results.json", encoding="utf-8") as f:
    data = json.load(f)
with open("README.md", encoding="utf-8") as f:
    readme = f.read()

errs = []
for sc_name, drift in data.get("thermal_drift", {}).items():
    if drift.get("detected"):
        errs.append(f"thermal drift detected in {sc_name}")

for sc_name, targets in data.get("scenarios", {}).items():
    for tgt, stats in targets.items():
        if stats.get("total_err", 0) != 0:
            errs.append(f"{sc_name}.{tgt} has total_err={stats.get('total_err')}")
        med = stats.get("median")
        if med is not None:
            formatted = f"{round(med):,}"
            if formatted not in readme:
                errs.append(f"README.md missing {sc_name}.{tgt} median {formatted}")

if errs:
    for e in errs:
        print(f"FAIL: {e}", file=sys.stderr)
    sys.exit(1)
PY
  then
    fail=1
  fi
fi

# 7. All Blood toolchain version references across docs/CI/scripts must match workspace.blood
if ! python3 - <<'PY'
import os, re, sys

with open("workspace.blood", encoding="utf-8") as f:
    m = re.search(r'^\s*toolchain:\s*"(0\.0\.\d+)"', f.read(), re.M)
if not m:
    print("FAIL: could not read toolchain pin from workspace.blood", file=sys.stderr)
    sys.exit(1)
pin = m.group(1)

files = [
    "README.md",
    "AGENTS.md",
    "CLAUDE.md",
    ".github/workflows/ci.yml",
    "scripts/check_pkg_consumer.sh",
    "examples/url_shortener/public/index.html",
]
errs = []
for path in files:
    if not os.path.isfile(path):
        continue
    with open(path, encoding="utf-8") as f:
        text = f.read()
    found = sorted({v for v in re.findall(r'(?<![0-9.])0\.0\.\d+(?![0-9.])', text) if v != pin})
    if found:
        errs.append(f"{path} contains Blood toolchain version(s) differing from workspace.blood ({pin}): {' '.join(found)}")
if errs:
    for e in errs:
        print(f"FAIL: {e}", file=sys.stderr)
    sys.exit(1)
PY
then
  fail=1
fi

# 8. README Quick start snippet must compile and pass blood lint with zero findings
if command -v blood >/dev/null 2>&1; then
  QS_TMP="$(mktemp -d)"
  trap 'rm -rf "$QS_TMP"' EXIT
  if ! python3 - "$QS_TMP" "$ROOT" <<'PY'
import os, re, shutil, sys

qs_tmp, root = sys.argv[1], sys.argv[2]
with open(os.path.join(root, "README.md"), encoding="utf-8") as f:
    md = f.read()
m = re.search(r'## Quick start\s+```blood\n(.*?)\n```', md, re.S)
if not m:
    print("FAIL: README.md is missing a fenced ```blood block under ## Quick start", file=sys.stderr)
    sys.exit(1)

with open(os.path.join(root, "workspace.blood"), encoding="utf-8") as f:
    ws_txt = f.read()
tm = re.search(r'^\s*toolchain:\s*"([^"]+)"', ws_txt, re.M)
tc = tm.group(1) if tm else "0.0.26"

shutil.copytree(os.path.join(root, "packages", "aortix"), os.path.join(qs_tmp, "packages", "aortix"))
demo_dir = os.path.join(qs_tmp, "demo")
os.makedirs(demo_dir, exist_ok=True)
with open(os.path.join(qs_tmp, "workspace.blood"), "w", encoding="utf-8") as f:
    f.write(f'Workspace {{\n    toolchain: "{tc}"\n    members: [\n        "packages/aortix"\n        "demo"\n    ]\n}}\n')
with open(os.path.join(demo_dir, "package.blood"), "w", encoding="utf-8") as f:
    f.write('Package {\n    name: "demo"\n    version: "0.1.0"\n    entry: "demo.main"\n    deps: [\n        Dep { name: "aortix", caps: [.Fs, .Net, .Clock, .Stdio, .Scheduler, .Process] }\n    ]\n}\n')
with open(os.path.join(demo_dir, "main.blood"), "w", encoding="utf-8") as f:
    f.write(m.group(1) + "\n")
PY
  then
    fail=1
  else
    if ! (cd "$QS_TMP" && blood check --all-errors && blood lint) >/dev/null 2>&1; then
      echo "FAIL: README.md ## Quick start snippet failed blood check or blood lint:" >&2
      (cd "$QS_TMP" && blood check --all-errors; blood lint) >&2 || true
      fail=1
    fi
  fi
  rm -rf "$QS_TMP"
  trap - EXIT
fi

if [ "$fail" -ne 0 ]; then
  exit 1
fi

echo "PASS: release hygiene checks succeeded"
