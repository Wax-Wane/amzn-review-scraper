#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="${ROOT_DIR}/.venv"
HOST_PORT="${HOST_COOKIE_PORT:-5123}"
ALLOW_ORIGIN="${HOST_COOKIE_ALLOW_ORIGIN:-http://localhost:8080}"
COOKIES_FILE="${ROOT_DIR}/cookies.json"

cd "${ROOT_DIR}"

if [[ ! -x "${ROOT_DIR}/scripts/setup_host_venv.sh" ]]; then
  chmod +x "${ROOT_DIR}/scripts/setup_host_venv.sh" 2>/dev/null || true
fi

if [[ ! -d "${VENV_DIR}" ]]; then
  echo "Creating host venv and installing host requirements..."
  "${ROOT_DIR}/scripts/setup_host_venv.sh"
fi

# shellcheck disable=SC1091
source "${VENV_DIR}/bin/activate"

# ============================================================================
# COOKIE SETUP
# ============================================================================

echo "=== Cookie Setup ==="

# Cookies are expected to be extracted separately and placed in the Cookies folder.
# This script assumes cookies.json already exists or will be provided.

if [[ -f "${COOKIES_FILE}" ]]; then
  echo "Found existing cookies.json"
  COOKIE_COUNT=$(jq 'length' "${COOKIES_FILE}" 2>/dev/null || python3 -c "import json; print(len(json.load(open('${COOKIES_FILE}'))))" 2>/dev/null || echo "?")
  echo "  Loaded ${COOKIE_COUNT} cookies"
else
  echo "No cookies.json found."
  echo "  Please run your separate cookie extraction script to create cookies.json"
  echo "  in the project root or place cookies in the Cookies folder."
fi
echo ""

# ============================================================================
# START SERVICES
# ============================================================================

echo "=== Starting Services ==="
echo "Starting host cookie service on http://127.0.0.1:${HOST_PORT}/extract-cookies"
echo "  (This allows runtime cookie extraction from the web UI)"
echo ""

python3 host_cookie_service.py \
  --host 127.0.0.1 \
  --port "${HOST_PORT}" \
  --out "${COOKIES_FILE}" \
  --allow-origin "${ALLOW_ORIGIN}" &

HOST_PID="$!"

cleanup() {
  if kill -0 "${HOST_PID}" >/dev/null 2>&1; then
    kill "${HOST_PID}" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT INT TERM

# Give host service time to start
sleep 1

echo "Starting Docker Compose (Ctrl+C to stop everything)..."
echo ""
docker compose up --build
