#!/usr/bin/env bash
# Build the extract Lambda package: build/extract.zip
#
# Lambda (python3.12 = Amazon Linux 2023, glibc 2.34) runs on arm64 (Graviton), so dependencies
# are installed as arm64 Linux wheels (manylinux_2_28 or older),
# whatever machine builds them. Only runtime dependencies go in (no pytest, faker, moto,
# pdfplumber...).
# Usage: bash scripts/build_lambda.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$REPO_ROOT/build"
PKG="$BUILD/extract"
cd "$REPO_ROOT"

rm -rf "$PKG" "$BUILD/extract.zip"
mkdir -p "$PKG"

# Exact versions from uv.lock: runtime dependencies only (no dev or eval groups), and not
# our own package (copied below).
uv export --frozen --no-default-groups --no-emit-project --no-hashes --format requirements-txt \
  > "$BUILD/requirements.txt"

uv pip install \
  --quiet \
  --target "$PKG" \
  --python-version 3.12 \
  --python-platform aarch64-manylinux_2_28 \
  --only-binary :all: \
  -r "$BUILD/requirements.txt"

# Our code: the invoiceflow package only (no tests, docs or eval data).
cp -r src/invoiceflow "$PKG/"
find "$PKG" -name "__pycache__" -type d -prune -exec rm -rf {} +

# Zip with Python (no "zip" program needed). Sorted paths and a fixed timestamp: the same code
# gives the same zip, so Terraform only redeploys on real changes.
uv run --no-project python - "$PKG" "$BUILD/extract.zip" <<'PY'
import sys, zipfile
from pathlib import Path

src, out = Path(sys.argv[1]), Path(sys.argv[2])
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
    for path in sorted(p for p in src.rglob("*") if p.is_file()):
        info = zipfile.ZipInfo(path.relative_to(src).as_posix(), date_time=(2026, 1, 1, 0, 0, 0))
        info.external_attr = (path.stat().st_mode & 0o777) << 16  # keep file permissions
        info.compress_type = zipfile.ZIP_DEFLATED
        zf.writestr(info, path.read_bytes())
PY
echo "Built $BUILD/extract.zip ($(du -h "$BUILD/extract.zip" | cut -f1))"
