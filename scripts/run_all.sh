#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="${ROOT_DIR}/.venv"
HOST_PORT="${HOST_COOKIE_PORT:-5123}"
ALLOW_ORIGIN="${HOST_COOKIE_ALLOW_ORIGIN:-http://localhost:5000}"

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

echo "Starting host cookie service on http://127.0.0.1:${HOST_PORT}/extract-cookies"
python3 host_cookie_service.py \
  --host 127.0.0.1 \
  --port "${HOST_PORT}" \
  --out "${ROOT_DIR}/cookies.json" \
  --allow-origin "${ALLOW_ORIGIN}" &

HOST_PID="$!"

cleanup() {
  if kill -0 "${HOST_PID}" >/dev/null 2>&1; then
    kill "${HOST_PID}" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT INT TERM

echo "Starting Docker Compose (Ctrl+C to stop everything)..."
docker compose up --build

