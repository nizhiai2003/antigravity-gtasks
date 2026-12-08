#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(python3 -c "import json; print(json.load(open('${ROOT_DIR}/plugin.json'))['version'])")"
DIST_DIR="${ROOT_DIR}/dist"
STAGE_DIR="$(mktemp -d)"

trap 'rm -rf "${STAGE_DIR}"' EXIT

mkdir -p "${DIST_DIR}"
PKG_ROOT="${STAGE_DIR}/gtasks"
mkdir -p "${PKG_ROOT}"

# Copy only clean distributable plugin files (never secrets, tests, caches, or .git)
cp "${ROOT_DIR}/plugin.json" "${PKG_ROOT}/"
cp "${ROOT_DIR}/agy-market.json" "${PKG_ROOT}/"
cp "${ROOT_DIR}/mcp_config.json" "${PKG_ROOT}/"
cp "${ROOT_DIR}/LICENSE" "${PKG_ROOT}/"
cp "${ROOT_DIR}/README.md" "${PKG_ROOT}/"
cp "${ROOT_DIR}/README.en.md" "${PKG_ROOT}/"
cp -R "${ROOT_DIR}/assets" "${PKG_ROOT}/assets"
cp -R "${ROOT_DIR}/skills" "${PKG_ROOT}/skills"
mkdir -p "${PKG_ROOT}/src"
cp "${ROOT_DIR}"/src/*.py "${PKG_ROOT}/src/"

# Strip any macOS metadata or bytecode if present
find "${PKG_ROOT}" -name ".DS_Store" -delete
find "${PKG_ROOT}" -name "__pycache__" -type d -exec rm -rf {} +

VERSIONED_TAR="${DIST_DIR}/gtasks-v${VERSION}.tar.gz"
LATEST_TAR="${DIST_DIR}/gtasks.tar.gz"

COPYFILE_DISABLE=1 tar -czf "${VERSIONED_TAR}" -C "${STAGE_DIR}" gtasks
cp "${VERSIONED_TAR}" "${LATEST_TAR}"

if command -v shasum >/dev/null 2>&1; then
  (cd "${DIST_DIR}" && shasum -a 256 "gtasks-v${VERSION}.tar.gz" "gtasks.tar.gz" > SHA256SUMS.txt)
elif command -v sha256sum >/dev/null 2>&1; then
  (cd "${DIST_DIR}" && sha256sum "gtasks-v${VERSION}.tar.gz" "gtasks.tar.gz" > SHA256SUMS.txt)
fi

echo "Packaged:"
ls -lh "${DIST_DIR}"
cat "${DIST_DIR}/SHA256SUMS.txt"
