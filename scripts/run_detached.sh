#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="${ROOT_DIR}/.venv"
HOST_PORT="${HOST_COOKIE_PORT:-5123}"
ALLOW_ORIGIN="${HOST_COOKIE_ALLOW_ORIGIN:-http://localhost:8080}"
COOKIES_FILE="${ROOT_DIR}/cookies.json"

cd "${ROOT_DIR}"

if [[ ! -d "${VENV_DIR}" ]]; then
  echo "Creating host venv..."
  "${ROOT_DIR}/scripts/setup_host_venv.sh"
fi

# shellcheck disable=SC1091
source "${VENV_DIR}/bin/activate"

# Check for cookies
if [[ -f "${COOKIES_FILE}" ]]; then
  echo "Found existing cookies.json"
else
  echo "WARNING: No cookies.json found. Please create it before scraping."
fi

# Start host cookie service in background (detached from terminal)
nohup python3 host_cookie_service.py \
  --host 127.0.0.1 \
  --port "${HOST_PORT}" \
  --out "${COOKIES_FILE}" \
  --allow-origin "${ALLOW_ORIGIN}" \
  > "${ROOT_DIR}/host_service.log" 2>&1 &

echo "Host cookie service started (PID: $!)"
echo "Logs: ${ROOT_DIR}/host_service.log"

# Give host service time to start
sleep 2

# Start Docker in detached mode
docker compose up --build -d

echo ""
echo "==================================="
echo "Services started in detached mode!"
echo "==================================="
echo ""
echo "Web UI: http://localhost:8080"
echo "Host Service: http://127.0.0.1:${HOST_PORT}"
echo ""
echo "View logs:"
echo "  docker compose logs -f"
echo "  tail -f ${ROOT_DIR}/host_service.log"
echo ""
echo "Stop everything:"
echo "  docker compose down"
echo "  pkill -f host_cookie_service.py"
