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

# Fixed timestamps: the same code gives the same zip, so Terraform only redeploys on real changes.
find "$PKG" -exec touch -t 202601010000 {} +
(cd "$PKG" && zip -q -r -X "$BUILD/extract.zip" .)
echo "Built $BUILD/extract.zip ($(du -h "$BUILD/extract.zip" | cut -f1))"
