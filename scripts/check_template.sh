#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SNAPSHOT=0
while [ "$#" -gt 0 ]; do
    case "$1" in
        --snapshot)
            SNAPSHOT=1
            shift
            ;;
        -h|--help)
            echo "Usage: $0 [--snapshot]"
            echo "  --snapshot  Test template/ against uncommitted working tree via a temporary git snapshot"
            exit 0
            ;;
        *)
            echo "Unknown argument: $1 (expected --snapshot or --help)" >&2
            exit 2
            ;;
    esac
done

TMP_DIR="$(mktemp -d)"
cleanup() {
    rm -rf "$TMP_DIR"
}
trap cleanup EXIT

if [ "$SNAPSHOT" -eq 1 ]; then
    SRC_REPO="$TMP_DIR/repo_snapshot"
    mkdir -p "$SRC_REPO/packages"
    cp "$REPO_ROOT/workspace.blood" "$SRC_REPO/"
    cp -R "$REPO_ROOT/packages/aortix" "$SRC_REPO/packages/aortix"
    (
        cd "$SRC_REPO"
        git init -q
        git add -A
        git -c user.name="aortix-check" -c user.email="check@local" commit -q -m "snapshot"
    )
    REV="$(git -C "$SRC_REPO" rev-parse HEAD)"
    SOURCE_LABEL="$REPO_ROOT (working-tree snapshot @ $REV)"
else
    SRC_REPO="$REPO_ROOT"
    REV="$(git -C "$REPO_ROOT" rev-parse HEAD)"
    SOURCE_LABEL="$REPO_ROOT @ $REV"
fi

cp -R "$REPO_ROOT/template" "$TMP_DIR/app"
rm -rf "$TMP_DIR/app/.blood" "$TMP_DIR/app/package.lock"

python3 - "$TMP_DIR/app/package.blood" "$SRC_REPO" "$REV" <<'PY'
import re, sys

pkg_path, src_repo, rev = sys.argv[1], sys.argv[2], sys.argv[3]
with open(pkg_path, encoding="utf-8") as f:
    txt = f.read()

new_src = f'source: .Git {{ url: "file://{src_repo}", rev: "{rev}", path: "packages/aortix" }}'
updated, n = re.subn(r'source:\s*\.Git\s*\{[^}]+\}', new_src, txt, count=1)
if n != 1:
    print(f"FAIL: could not rewrite .Git source in {pkg_path}", file=sys.stderr)
    sys.exit(1)

with open(pkg_path, "w", encoding="utf-8") as f:
    f.write(updated)
PY

echo "Checking standalone template/ against $SOURCE_LABEL ..."
(
    cd "$TMP_DIR/app"
    blood pkg lock
    blood check --all-errors
    blood test
    blood lint
)
echo "PASS: standalone template/ check succeeded"
