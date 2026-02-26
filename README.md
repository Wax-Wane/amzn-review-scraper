# Amazon Review Scraper (Web UI + Docker)

This project provides a Flask web UI that scrapes Amazon product details + reviews and exports an Excel file.

It supports two cookie paths:
- Upload `cookies.json` via the UI (works everywhere, including Docker).
- Extract cookies from your current Chrome session on the host:
  - macOS: supported via a host helper.
  - Windows: supported when running the host helper inside WSL (extracts from Windows Chrome).

## Ports

- Web UI (Flask): `http://localhost:8080`
- Host cookie service (host-only helper): `http://localhost:5123`

## Quick Start (Recommended)

Run the host cookie helper + Docker UI together:
```sh
./scripts/run_all.sh
```

This will:
1. **Extract cookies from Chrome** (before starting Docker) if Chrome is not running
2. Start the host cookie service for runtime extraction
3. Start the Flask web UI in Docker

Then open `http://localhost:8080`. Cookies will be pre-loaded if extraction succeeded.

## Prerequisites

### macOS
- Docker Desktop
- Python 3 (`python3`)
- Google Chrome (logged into Amazon in the profile you want to use)

### Windows (WSL)
- WSL 2 enabled
- A Linux distro in WSL (Ubuntu is fine)
- Docker Desktop with WSL integration enabled (so `docker`/`docker compose` work inside WSL)
- Google Chrome on Windows (logged into Amazon)
- From inside WSL, `powershell.exe` must be reachable (this is used to decrypt the Windows Chrome key via DPAPI)

## Setup On A New Machine

### 1) Clone
```sh
git clone <your-repo-url>
cd amazon-review-scrapper
```

### 2) Host venv for cookie extraction (macOS + Windows/WSL)

This venv is only used for the host helper that extracts cookies. The scraper itself runs in Docker.
```sh
./scripts/setup_host_venv.sh
```

This creates `./.venv` and installs `host_requirements.txt` (currently `selenium` and `cryptography`).

## Run

### Option A: Run everything (host cookie service + Docker)
```sh
./scripts/run_all.sh
```

What this does:
1. **Pre-Docker Cookie Extraction**: Attempts to extract cookies from Chrome before starting services
   - Skips if Chrome is running (file lock prevents access)
   - Uses existing `cookies.json` if fresh (within 60 minutes)
   - Shows warnings if no cookies available
2. Starts the host cookie service on `127.0.0.1:5123` for runtime extraction
3. Starts `docker compose up --build` (Flask UI on `localhost:6000`)

In the UI:
- If cookies were pre-extracted, the scraper will use them automatically
- Click **Use Current Chrome Session (macOS/WSL)** to extract fresh cookies (if Chrome is closed)
- Click **Start Scraping**
- When scraping completes, the UI can auto-download `amazon_products.xlsx` (toggle in the UI)

**Environment Variables:**
- `COOKIE_MAX_AGE` (default: 60) - Maximum age in minutes for existing cookies.json before refresh is attempted

### Option B: Extract cookies manually first, then run
```sh
# Extract cookies before starting (gives you control over when to close Chrome)
./scripts/extract_cookies.sh

# Then run everything
./scripts/run_all.sh
```

### Option C: Run Docker only (manual cookie upload)
```sh
docker compose up --build
```
Open `http://localhost:8080`, upload your `cookies.json`, and run the scraper.

## Output

The scraper writes:
- Excel: `./output/amazon_products.xlsx`

In Docker, the repo directory is mounted into the container as `/app/data`, so outputs appear in your repo folder.

## Cookie Extraction Details

### Why the host service exists

When the UI runs in Docker, the Flask server is running on Linux. It cannot access:
- Your macOS Chrome profile/Keychain
- Your Windows Chrome profile/DPAPI secrets

So cookie extraction must run on the host OS, via `host_cookie_service.py`, and write `./cookies.json` that Docker can read.

### macOS extraction
- Implemented in `chrome_cookies_macos.py`.
- Uses a SQLite decrypt attempt first, then falls back to Selenium launching Chrome to read decrypted cookies.

### Windows extraction (WSL)
- Implemented in `chrome_cookies_windows_wsl.py`.
- Runs in WSL but reads Windows Chrome files under `/mnt/c/...`.
- Uses `powershell.exe` DPAPI unprotect to decrypt the Chrome master key and legacy DPAPI cookies.
- Uses AES-GCM (via `cryptography`) to decrypt `v10/v11` cookies.

## Troubleshooting

### "Cookie extraction is macOS-only (darwin)" but I'm on macOS
That means the UI is being served by Docker (Linux). Use `./scripts/run_all.sh` and the UI button will call the host helper on port `5123`.

### UI button says it can’t reach the host helper
Make sure the host helper is running:
```sh
source .venv/bin/activate
python3 host_cookie_service.py
```

### Windows/WSL: Chrome file lock errors
Chrome on Windows locks its cookie database while running. The scraper now handles this by:
1. Attempting pre-Docker extraction (best chance if Chrome is closed)
2. Using existing `cookies.json` if fresh (within 60 minutes)
3. Providing clear warnings if extraction fails

**To extract fresh cookies:**
1. Close Chrome on Windows completely
2. Run `./scripts/extract_cookies.sh` (standalone) or `./scripts/run_all.sh`
3. Chrome will remain closed until extraction completes

**Alternative**: Use a browser extension to export cookies manually:
- EditThisCookie (Chrome Web Store) → Export as JSON → Save to `./cookies.json`
- Cookie-Editor → Export → Netscape/JSON → Save to `./cookies.json`

### Windows/WSL: `powershell.exe` not found
Ensure you are running the host helper inside WSL and that WSL can execute Windows binaries.
Try:
```sh
powershell.exe -NoProfile -Command '$PSVersionTable.PSVersion'
```

### No cookies found
Log into Amazon in Chrome first, then retry extraction.

## Configuration

### Host helper env vars (used by `scripts/run_all.sh`)
- `HOST_COOKIE_PORT` (default `5123`)
- `HOST_COOKIE_ALLOW_ORIGIN` (default `http://localhost:8080`)

### Chrome profile selection (advanced)
The host extraction endpoints accept optional JSON fields:
- `profile` (e.g. `Default`, `Profile 2`)
- `user_data_dir` (full path)
- `interactive` (macOS Selenium fallback: `true` to run non-headless)

## Development Notes

- Web app: `app.py` (Flask)
- Scraper: `scraper.py` (Selenium + BeautifulSoup)
- UI: `templates/index.html`, `static/style.css`
- Host cookie service: `host_cookie_service.py`

