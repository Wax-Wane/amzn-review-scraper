# Amazon Review Scraper - Agent Guide

## Project Overview

This is a **Flask-based web application** that scrapes Amazon product details and reviews, exporting the data to an Excel file. It uses Selenium with undetected-chromedriver to bypass bot detection and supports authenticated scraping via cookie injection.

**Key Capabilities:**
- Web UI for managing scraping jobs
- Automatic cookie extraction from Chrome (macOS and Windows via WSL)
- Product name, highlights, and review extraction
- Excel export with formatted output
- Dockerized deployment

## Technology Stack

| Component | Technology |
|-----------|------------|
| Backend | Python 3.11, Flask 3.0.0 |
| Web Scraping | Selenium 4.17.2, undetected-chromedriver 3.5.5, BeautifulSoup 4.12.3 |
| Data Export | openpyxl 3.1.2 (Excel generation) |
| Frontend | Vanilla HTML/CSS/JS (modern dark theme) |
| Containerization | Docker, Docker Compose |
| Cookie Decryption | cryptography (AES-GCM), CommonCrypto (macOS), DPAPI (Windows) |

## Project Structure

```
amazon-review-scrapper/
├── app.py                          # Flask web application (main entry)
├── scraper.py                      # Core scraping logic (Selenium + BeautifulSoup)
├── host_cookie_service.py          # Host-side cookie extraction HTTP service
├── chrome_cookies_macos.py         # macOS Chrome cookie extraction (Keychain + AES)
├── chrome_cookies_windows_wsl.py   # Windows Chrome cookie extraction via WSL
├── requirements.txt                # Docker Python dependencies
├── host_requirements.txt           # Host venv dependencies (selenium, cryptography)
├── Dockerfile                      # Docker image definition
├── docker-compose.yml              # Docker Compose configuration
├── link.csv                        # Sample input file (product_link, review_link)
├── review_link.txt                 # Sample review link
├── scripts/
│   ├── run_all.sh                  # Start host service + Docker (recommended)
│   └── setup_host_venv.sh          # Create host virtual environment
├── templates/
│   └── index.html                  # Web UI (single-page application)
├── static/
│   └── style.css                   # Dark theme CSS
└── output/                         # Output directory for Excel files
```

## Architecture

### Two-Process Architecture

The project uses a **two-process architecture** to handle cross-platform cookie extraction:

1. **Flask App (Docker - Port 8080)**: Main web UI and scraper
   - Runs in Docker (Linux environment)
   - Cannot directly access host OS Chrome profiles

2. **Host Cookie Service (Host - Port 5123)**: Cookie extraction helper
   - Runs directly on the host machine (macOS or WSL)
   - Has access to Chrome profiles and OS keychain/DPAPI

### Cookie Extraction Flow

```
User clicks "Use Current Chrome Session"
         ↓
Browser calls POST /extract-cookies (Flask, port 8080)
         ↓
If running in Docker → error (macOS-only/Darwin required)
         ↓
Browser falls back to POST localhost:5123/extract-cookies
         ↓
Host service extracts cookies from Chrome
         ↓
Cookies written to ./cookies.json (shared volume)
         ↓
Flask app reads cookies.json for authenticated scraping
```

### Platform Support

| Platform | Cookie Extraction | Notes |
|----------|-------------------|-------|
| macOS (host) | ✅ Native | Uses Keychain + AES decryption or Selenium fallback |
| Windows + WSL | ✅ Via WSL | Uses PowerShell DPAPI + AES-GCM decryption |
| Windows (native) | ❌ Not supported | Use WSL instead |
| Linux (native) | ❌ Not supported | Upload cookies.json manually |
| Docker only | ⚠️ Partial | Requires host helper for cookie extraction |

## Build and Run Commands

### Quick Start (Recommended)

```bash
# Start both host cookie service and Docker
# Automatically extracts cookies before starting if Chrome is not running
./scripts/run_all.sh
```

Then open http://localhost:8080

### Extract Cookies Manually (Before Starting)

```bash
# Standalone extraction - useful when you need to close Chrome first
./scripts/extract_cookies.sh

# Or with force overwrite
./scripts/extract_cookies.sh --force
```

This extracts cookies before Docker starts, avoiding file lock issues when Chrome is running.

### Docker Only (Manual Cookie Upload)

```bash
docker compose up --build
```

Then manually upload `cookies.json` via the web UI.

### Development Mode (Host Only)

```bash
# Create and activate host venv
source .venv/bin/activate

# Run host cookie service only
python3 host_cookie_service.py --port 5123

# In another terminal, run Flask directly
python3 app.py
```

## Environment Variables

### Host Cookie Service

| Variable | Default | Description |
|----------|---------|-------------|
| `HOST_COOKIE_PORT` | `5123` | Port for host cookie service |
| `HOST_COOKIE_ALLOW_ORIGIN` | `http://localhost:8080` | CORS allowed origin |

### Flask App (Docker)

| Variable | Default | Description |
|----------|---------|-------------|
| `DATA_DIR` | `/app/data` | Data directory path |
| `PYTHONUNBUFFERED` | `1` | Disable Python output buffering |

### Cookie Extraction (Advanced)

| Variable | Description |
|----------|-------------|
| `CHROME_USER_DATA_DIR` | Custom Chrome user data directory |
| `CHROME_PROFILE` | Chrome profile name (e.g., `Default`, `Profile 2`) |
| `WIN_CHROME_USER_DATA_DIR` | Windows Chrome path (for WSL extraction) |

## Code Style Guidelines

### Python Conventions

- **Docstrings**: Use triple-quoted docstrings for module and function documentation
- **Type hints**: Minimal use; prefer clear variable names
- **Error handling**: Use try-except with fallback strategies, especially for platform-specific code
- **Constants**: UPPER_CASE for configuration constants (e.g., `TOTAL_REVIEWS_WANTED = 50`)
- **Private functions**: Prefix with underscore (e.g., `_extract_cookies_for_platform`)

### Example Pattern

```python
def _extract_cookies_for_platform(body: dict):
    """Extract cookies based on the current platform."""
    try:
        # Platform-specific extraction
        if platform.system() == "Darwin":
            return extract_amazon_cookies_macos(...)
        # ...
    except ChromeCookieExtractError as e:
        # Return user-friendly error
        raise
```

### JavaScript Conventions (Frontend)

- Use vanilla JavaScript (no frameworks)
- Async/await for API calls
- Event delegation for dynamic elements
- State management via simple global variables

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/` | GET | Main web UI |
| `/upload-cookies` | POST | Upload cookies.json file |
| `/extract-cookies` | POST | Extract cookies from Chrome (macOS/WSL only) |
| `/run` | POST | Start scraping job |
| `/status` | GET | Get current scraping status |
| `/download` | GET | Download Excel result |
| `/reset` | POST | Reset scraper state |

## Scraping Configuration

Edit these constants in `scraper.py`:

```python
TOTAL_REVIEWS_WANTED = 50   # Target reviews per product
PAGES_TO_SCRAPE = 5         # Maximum review pages to traverse
```

## Testing Strategy

This project does not have automated unit tests. Testing is done manually:

1. **Cookie Extraction Test**: Click "Use Current Chrome Session" and verify cookies.json is created
2. **Scraping Test**: Enter valid Amazon product/review links and verify Excel output
3. **Docker Test**: Run `./scripts/run_all.sh` and verify all components start correctly

### Manual Test Checklist

- [ ] Host venv setup works (`./scripts/setup_host_venv.sh`)
- [ ] Cookie extraction works on target platform (macOS/WSL)
- [ ] Flask UI loads at http://localhost:8080
- [ ] File upload accepts valid cookies.json
- [ ] Scraping completes and produces Excel output
- [ ] Excel file contains expected columns: Product Name, Product URL, Top Highlights, Reviews

## Security Considerations

1. **Cookie Handling**: Cookies are stored in plaintext JSON (`cookies.json`). Keep this file secure.
2. **Host Service**: The host cookie service binds to `127.0.0.1` (localhost only) to prevent external access.
3. **CORS**: Host service validates `Access-Control-Allow-Origin` against configured origin.
4. **File Uploads**: Flask app limits uploads to 16MB (`MAX_CONTENT_LENGTH`).
5. **DPAPI/AES Keys**: Cookie decryption keys are handled in memory only, never written to disk.

## Common Issues and Troubleshooting

### "Cookie extraction is macOS-only (darwin)" Error

**Cause**: Flask is running in Docker (Linux), not natively on macOS.

**Solution**: Use `./scripts/run_all.sh` to start both the host service and Docker.

### Chrome File Lock (Windows/WSL)

**Cause**: Chrome on Windows uses mandatory file locking. When Chrome is running, no process can read the `Cookies` file.

**Solutions**:
1. **Pre-extract cookies** (Recommended): Close Chrome, run `./scripts/extract_cookies.sh`, then start services
2. **Use existing cookies**: `run_all.sh` automatically uses `cookies.json` if fresh (< 60 minutes)
3. **Browser extension**: Use EditThisCookie or Cookie-Editor to export cookies manually

### "PowerShell not found" in WSL

**Cause**: WSL interop is not working or Windows is not accessible at `/mnt/c/`.

**Solution**: Run `wsl --shutdown` in Windows PowerShell, then retry.

### No Cookies Found

**Cause**: Not logged into Amazon in Chrome, or using wrong Chrome profile.

**Solution**: Log into Amazon in Chrome, then retry extraction. Check `CHROME_PROFILE` environment variable.

## Deployment Notes

- The Docker container runs as root (required for Chrome/Chromedriver)
- Shared memory size is set to 2GB (`shm_size: '2gb'`) for Chrome stability
- The current directory is mounted as `/app/data` in the container
- Output files appear in `./output/` on the host

## Dependencies

### Docker Image
- Based on `python:3.11-slim`
- Installs Google Chrome and ChromeDriver
- See `requirements.txt` for Python packages

### Host Environment
- Python 3 with venv support
- `selenium` and `cryptography` packages
- macOS: Keychain access for Chrome Safe Storage
- WSL: `powershell.exe` accessible for DPAPI operations

## Cursor Cloud specific instructions

### Docker on Cloud VMs

The default dev path is **Docker Compose** (Flask + Chrome in-container). Cloud VMs may not ship with Docker preinstalled. If `docker` is missing, install Docker Engine and use `fuse-overlayfs` as the storage driver (nested container / Firecracker environments). Start `dockerd` manually if systemd does not start it (`sudo dockerd` in the background). If you see `permission denied` on `/var/run/docker.sock`, add your user to the `docker` group (`sudo usermod -aG docker $USER`, then start a new shell). Avoid `sudo chmod 666 /var/run/docker.sock`: it grants every user and process on the host full control of the Docker daemon, which is equivalent to unrestricted root access. Only consider it as a last resort on a throwaway single-user VM, never in shared or longer-lived environments.

After the image exists, start the app:

```bash
cd /agent/repos/amzn-review-scraper   # or your clone path
docker compose up --build             # first time or after Dockerfile/requirements changes
```

Web UI: `http://localhost:8080`. Project root is bind-mounted to `/app/data` (`DATA_DIR`); outputs land in `./output/`.

### Host cookie service (optional)

Cookie extraction from Chrome is **not supported on Linux**. On Cloud VMs, use **Upload cookies** in the UI or place `cookies.json` in the repo root before scraping. The host helper (`host_cookie_service.py` on port 5123) is only needed for macOS/WSL “Use Current Chrome Session” flows; `./scripts/setup_host_venv.sh` prepares `./.venv` for that helper.

### Scraping without cookies

Public product pages can still be scraped without `cookies.json`; review counts may be lower or show “No reviews found” if Amazon blocks unauthenticated access. For full review extraction, upload a valid `cookies.json` from a logged-in Amazon session.

### Quick API smoke test

```bash
curl -s http://localhost:8080/status
curl -s -X POST http://localhost:8080/reset
curl -s -X POST http://localhost:8080/run -H 'Content-Type: application/json' \
  -d '{"products":[{"product_link":"https://www.amazon.com/dp/B0F4XHWN2R","review_link":"https://www.amazon.com/product-reviews/B0F4XHWN2R"}]}'
```

Poll `/status` until `complete`, then `GET /download` or read `./output/amazon_products.xlsx`.

### Lint / tests

There is no automated test suite or linter config in this repo. Validate setup by loading the UI and completing a short scrape job as above.
