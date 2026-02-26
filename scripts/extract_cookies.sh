#!/usr/bin/env bash
# Standalone cookie extraction script
# Usage: ./scripts/extract_cookies.sh [--force]

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="${ROOT_DIR}/.venv"
COOKIES_FILE="${ROOT_DIR}/cookies.json"
FORCE=0

cd "${ROOT_DIR}"

# Parse arguments
while [[ $# -gt 0 ]]; do
  case $1 in
    --force|-f)
      FORCE=1
      shift
      ;;
    *)
      echo "Unknown option: $1"
      echo "Usage: $0 [--force]"
      exit 1
      ;;
  esac
done

# Setup venv if needed
if [[ ! -d "${VENV_DIR}" ]]; then
  echo "Creating host venv..."
  if [[ -x "${ROOT_DIR}/scripts/setup_host_venv.sh" ]]; then
    "${ROOT_DIR}/scripts/setup_host_venv.sh"
  else
    echo "Error: setup_host_venv.sh not found"
    exit 1
  fi
fi

source "${VENV_DIR}/bin/activate"

check_chrome_running() {
  if command -v tasklist.exe &>/dev/null; then
    tasklist.exe 2>/dev/null | grep -i "chrome.exe" >/dev/null 2>&1
    return $?
  fi
  return 1
}

echo "=== Chrome Cookie Extraction ==="
echo ""

if [[ -f "${COOKIES_FILE}" && ${FORCE} -eq 0 ]]; then
  echo "Found existing cookies.json"
  echo "  Location: ${COOKIES_FILE}"
  echo "  Modified: $(stat -c '%y' "${COOKIES_FILE}" 2>/dev/null || stat -f '%Sm' "${COOKIES_FILE}" 2>/dev/null)"
  echo ""
  echo "Use --force to overwrite, or delete the file first."
  exit 0
fi

if check_chrome_running; then
  echo "⚠️  WARNING: Chrome is currently running on Windows"
  echo ""
  echo "Chrome locks its cookie database, preventing extraction."
  echo ""
  echo "Options:"
  echo "  1. Close Chrome on Windows, then re-run this script"
  echo "  2. Use a browser extension to export cookies manually:"
  echo "     - EditThisCookie (Chrome Web Store)"
  echo "     - Cookie-Editor"
  echo "     Export as JSON and save to: ${COOKIES_FILE}"
  echo ""
  read -p "Try extraction anyway? (y/N): " -n 1 -r
  echo ""
  if [[ ! $REPLY =~ ^[Yy]$ ]]; then
    exit 1
  fi
  echo ""
fi

echo "Extracting cookies from Chrome..."
echo ""

python3 << PYTHON
import sys
import os
sys.path.insert(0, "${ROOT_DIR}")

try:
    from chrome_cookies_windows_wsl import extract_amazon_cookies_windows_wsl, WindowsCookieExtractError
    import json
    
    print("Connecting to Chrome profile...")
    cookies = extract_amazon_cookies_windows_wsl()
    
    with open("${COOKIES_FILE}", "w") as f:
        json.dump(cookies, f, indent=2)
    
    print("")
    print(f"✅ Successfully extracted {len(cookies)} Amazon cookies")
    print(f"   Saved to: ${COOKIES_FILE}")
    print("")
    print("Sample cookies found:")
    for c in cookies[:5]:
        print(f"   - {c['name']} (domain: {c['domain']})")
    if len(cookies) > 5:
        print(f"   ... and {len(cookies) - 5} more")
    
except WindowsCookieExtractError as e:
    print("")
    print(f"❌ Extraction failed: {e}")
    sys.exit(1)
except Exception as e:
    print("")
    print(f"❌ Unexpected error: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)
PYTHON

echo ""
echo "Done! You can now start the scraper with: ./scripts/run_all.sh"
