#!/usr/bin/env python3
"""
Amazon Product Scraper - Web UI
Flask application providing a modern web interface for the scraper.
"""

import os
import json
import threading
import time
import sys
from flask import Flask, render_template, request, jsonify, send_file
from werkzeug.utils import secure_filename

# Import scraper functions
from scraper import (
    setup_driver, load_cookies, scrape_product, save_to_excel
)

import platform

try:
    # Optional: only needed for macOS "extract from current Chrome session" feature.
    from chrome_cookies_macos import extract_amazon_cookies_macos, ChromeCookieExtractError
except Exception:
    extract_amazon_cookies_macos = None

    class ChromeCookieExtractError(RuntimeError):
        pass

try:
    # Optional: only needed for Windows/WSL "extract from current Chrome session" feature.
    from chrome_cookies_windows_wsl import extract_amazon_cookies_windows_wsl, WindowsCookieExtractError
except Exception:
    extract_amazon_cookies_windows_wsl = None

    class WindowsCookieExtractError(RuntimeError):
        pass


def _is_wsl() -> bool:
    """Detect if running inside Windows Subsystem for Linux (WSL)."""
    if os.environ.get("WSL_INTEROP") or os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        with open("/proc/version", "r") as f:
            v = f.read().lower()
        return "microsoft" in v or "wsl" in v
    except Exception:
        return False


def _extract_cookies_for_platform(body: dict):
    """
    Extract cookies based on the current platform:
    - macOS: use extract_amazon_cookies_macos
    - WSL: use extract_amazon_cookies_windows_wsl (extracts from Windows Chrome)
    - Windows native: not supported (requires different approach)
    - Linux: not supported
    """
    interactive = bool(body.get("interactive", False))
    profile = body.get("profile") or None
    user_data_dir = body.get("user_data_dir") or None
    limit = body.get("limit") or None

    current_platform = platform.system()
    is_wsl_env = _is_wsl()

    # Handle macOS
    if current_platform == "Darwin":
        if extract_amazon_cookies_macos is None:
            raise ChromeCookieExtractError("Cookie extraction module not available.")
        return extract_amazon_cookies_macos(
            profile=profile,
            user_data_dir=user_data_dir,
            limit=limit,
            interactive=interactive,
        )

    # Handle WSL (extract from Windows Chrome)
    if is_wsl_env:
        if extract_amazon_cookies_windows_wsl is None:
            raise WindowsCookieExtractError(
                "Windows/WSL extractor not available. Ensure required modules are installed (cryptography)."
            )
        return extract_amazon_cookies_windows_wsl(
            profile=profile,
            user_data_dir=user_data_dir,
            limit=limit,
        )

    # Handle Windows native
    if current_platform == "Windows":
        raise ChromeCookieExtractError(
            "Native Windows extraction is not supported. "
            "Please run from WSL (Windows Subsystem for Linux) to extract Windows Chrome cookies."
        )

    # Handle other platforms (Linux, etc.)
    raise ChromeCookieExtractError(
        f"Cookie extraction is not supported on this platform ({current_platform}). "
        "Supported platforms: macOS, WSL (Windows Subsystem for Linux)."
    )


def _extract_cookies_from_db(db_path: str, local_state_path: str = None):
    """
    Extract Amazon cookies from a local Chrome Cookies SQLite database file.
    This works when the user has manually copied the Cookies file to the project.
    
    If local_state_path is provided and we're on Windows/WSL, attempts to decrypt
    encrypted cookies using Windows DPAPI.
    
    Args:
        db_path: Path to the Cookies SQLite file
        local_state_path: Optional path to Local State file for decryption
    
    Returns:
        List of cookie dictionaries
    """
    import sqlite3
    import base64
    import json
    from pathlib import Path
    
    if not os.path.exists(db_path):
        raise RuntimeError(f"Cookie database not found at: {db_path}")
    
    # Try to decrypt using Windows/WSL method if Local State is available
    master_key = None
    can_decrypt = False
    
    if local_state_path and os.path.exists(local_state_path):
        try:
            # Try to import and use Windows decryption
            from chrome_cookies_windows_wsl import (
                _load_master_key, 
                _decrypt_cookie_value,
                WindowsCookieExtractError
            )
            master_key = _load_master_key(local_state_path)
            can_decrypt = True
        except Exception as e:
            # Can't decrypt (not WSL, no PowerShell, or error)
            pass
    
    # Connect to the SQLite database
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    try:
        # Get Amazon cookies
        cursor.execute("""
            SELECT host_key, name, path, is_secure, expires_utc, value, encrypted_value
            FROM cookies
            WHERE host_key = ? OR host_key LIKE ?
        """, ("amazon.com", "%.amazon.com"))
        
        cookies = []
        encrypted_skipped = 0
        
        for row in cursor.fetchall():
            host_key, name, path, is_secure, expires_utc, value, encrypted_value = row
            
            if not name:
                continue
            
            # Get cookie value
            cookie_val = value or ""
            
            # Try to decrypt if needed and possible
            if not cookie_val and encrypted_value:
                if can_decrypt and master_key:
                    try:
                        from chrome_cookies_windows_wsl import _decrypt_cookie_value, WindowsCookieExtractError
                        decrypted = _decrypt_cookie_value(master_key, encrypted_value)
                        if decrypted:
                            cookie_val = decrypted
                        else:
                            encrypted_skipped += 1
                            continue
                    except WindowsCookieExtractError as e:
                        # Re-raise v20 AppBound error with more context
                        if "v20_APPBOUND_ENCRYPTION" in str(e):
                            raise RuntimeError(
                                "Chrome v20 AppBound Encryption detected. "
                                "Your cookies are encrypted with a format that requires SYSTEM-level access. "
                                "Please use one of these alternatives:\n\n"
                                "1. Use a browser extension (EditThisCookie or Cookie-Editor) to export cookies.json\n"
                                "2. Use Chrome version older than 127\n"
                                "3. Run cookie extraction directly on Windows with SYSTEM privileges"
                            )
                        encrypted_skipped += 1
                        continue
                    except Exception:
                        encrypted_skipped += 1
                        continue
                else:
                    # Can't decrypt without platform-specific key
                    encrypted_skipped += 1
                    continue
            
            if not cookie_val:
                continue
            
            cookie = {
                "name": name,
                "value": cookie_val,
                "domain": host_key,
                "path": path or "/",
            }
            if is_secure:
                cookie["secure"] = True
            if expires_utc:
                # Convert Chrome time (microseconds since 1601) to Unix timestamp
                epoch_delta = 11644473600
                expiry = int(expires_utc / 1000000 - epoch_delta)
                if expiry > 0:
                    cookie["expiry"] = expiry
            
            cookies.append(cookie)
        
        if encrypted_skipped > 0:
            print(f"Note: Skipped {encrypted_skipped} encrypted cookies (could not decrypt)")
        
        return cookies
        
    finally:
        conn.close()

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB max file size

# Global state for scraping progress
scrape_state = {
    'status': 'idle',  # idle, running, complete, error
    'message': '',
    'progress': 0,
    'result_file': None
}

# Data directory
DATA_DIR = os.environ.get('DATA_DIR', '/app/data')


@app.route('/')
def index():
    """Serve the main UI."""
    return render_template('index.html')


@app.route('/upload-cookies', methods=['POST'])
def upload_cookies():
    """Handle cookie file upload."""
    if 'cookies' not in request.files:
        return jsonify({'success': False, 'error': 'No file provided'}), 400
    
    file = request.files['cookies']
    if file.filename == '':
        return jsonify({'success': False, 'error': 'No file selected'}), 400
    
    try:
        # Read and validate JSON
        content = file.read().decode('utf-8')
        cookies = json.loads(content)
        
        if not isinstance(cookies, list):
            return jsonify({'success': False, 'error': 'Invalid cookie format - must be array'}), 400
        
        # Save to cookies file
        cookies_path = os.path.join(DATA_DIR, 'cookies.json')
        with open(cookies_path, 'w') as f:
            json.dump(cookies, f, indent=2)
        
        return jsonify({
            'success': True, 
            'message': f'Uploaded {len(cookies)} cookies'
        })
    except json.JSONDecodeError:
        return jsonify({'success': False, 'error': 'Invalid JSON file'}), 400
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/extract-cookies', methods=['POST'])
def extract_cookies():
    """
    Extract Amazon cookies from the current Chrome session/profile and save them as cookies.json.
    
    Platform support:
    - macOS: Extracts from macOS Chrome via Keychain
    - WSL (Windows Subsystem for Linux): Extracts from Windows Chrome via /mnt/c
    - Windows native / Linux native: Not supported
    
    This avoids requiring users to manually export cookies.
    """
    try:
        body = request.get_json(silent=True) or {}
        
        # Route to appropriate extractor based on platform
        cookies = _extract_cookies_for_platform(body)
        
        os.makedirs(DATA_DIR, exist_ok=True)
        cookies_path = os.path.join(DATA_DIR, 'cookies.json')
        with open(cookies_path, 'w') as f:
            json.dump(cookies, f, indent=2)

        return jsonify({
            'success': True,
            'message': f'Extracted {len(cookies)} cookies from Chrome',
        })
    except (ChromeCookieExtractError, WindowsCookieExtractError) as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/extract-from-local-db', methods=['POST'])
def extract_from_local_db():
    """
    Extract Amazon cookies from a locally copied Chrome Cookies database file.
    User should copy their Cookies file to the project directory first.
    """
    try:
        body = request.get_json(silent=True) or {}
        
        # Get the database file path from request, or use default locations
        db_filename = body.get('db_filename', 'Cookies')
        
        # Look for the database file in common locations
        possible_paths = [
            os.path.join(DATA_DIR, db_filename),
            os.path.join(DATA_DIR, 'Cookies'),
            os.path.join(DATA_DIR, 'cookies.db'),
            os.path.join('/app/data', db_filename),
            # Also check in current directory (for mounted volumes)
            os.path.join('.', db_filename),
        ]
        
        db_path = None
        for path in possible_paths:
            if os.path.exists(path):
                db_path = path
                break
        
        if not db_path:
            return jsonify({
                'success': False, 
                'error': f'Cookies database file not found. Please copy your Chrome "Cookies" file to the project directory. '
                        f'Looked for: {", ".join(possible_paths)}'
            }), 400
        
        # Also look for Local State file for potential decryption
        local_state_paths = [
            os.path.join(DATA_DIR, 'Local State'),
            os.path.join('/app/data', 'Local State'),
            os.path.join('.', 'Local State'),
        ]
        local_state_path = None
        for path in local_state_paths:
            if os.path.exists(path):
                local_state_path = path
                break
        
        # Extract cookies from the database
        cookies = _extract_cookies_from_db(db_path, local_state_path)
        
        if not cookies:
            return jsonify({
                'success': False,
                'error': 'No Amazon cookies found in the database. Make sure you are logged into Amazon in Chrome.'
            }), 400
        
        # Save to cookies.json
        os.makedirs(DATA_DIR, exist_ok=True)
        cookies_path = os.path.join(DATA_DIR, 'cookies.json')
        with open(cookies_path, 'w') as f:
            json.dump(cookies, f, indent=2)
        
        # Count encrypted vs unencrypted
        encrypted_note = ""
        if local_state_path:
            encrypted_note = " (unencrypted cookies only - encrypted cookies require platform-specific decryption)"
        
        return jsonify({
            'success': True,
            'message': f'Extracted {len(cookies)} cookies from {os.path.basename(db_path)}{encrypted_note}',
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


def run_scraper(products):
    """Run the scraper in a background thread for multiple products."""
    global scrape_state
    
    try:
        scrape_state['status'] = 'running'
        scrape_state['message'] = 'Starting Chrome driver...'
        scrape_state['progress'] = 5
        
        # Setup driver
        driver = setup_driver()
        
        scrape_state['message'] = 'Authenticating...'
        scrape_state['progress'] = 10
        
        # Navigate to Amazon first for cookies
        driver.get("https://www.amazon.com")
        time.sleep(2)
        
        # Load cookies
        cookies_path = os.path.join(DATA_DIR, 'cookies.json')
        if os.path.exists(cookies_path):
            load_cookies(driver, cookies_path)
            driver.refresh()
            time.sleep(2)
        
        all_products_data = []
        total_products = len(products)
        
        for i, product in enumerate(products, 1):
            pl = product['product_link']
            rl = product['review_link']
            
            scrape_state['message'] = f'Scraping product {i}/{total_products}...'
            # Progress calculation: 10% (startup) + (85% * current_index / total)
            current_progress = 10 + int(85 * (i - 1) / total_products)
            scrape_state['progress'] = current_progress
            
            # Scrape the product
            try:
                product_data = scrape_product(driver, pl, rl)
                all_products_data.append(product_data)
            except Exception as e:
                print(f"Error scraping product {i}: {e}")
                # Add partial data or continue
                all_products_data.append({
                    "name": "Error scraping product",
                    "url": pl,
                    "reviews": []
                })
            
            # Delay between products
            if i < total_products:
                time.sleep(3)
        
        scrape_state['message'] = 'Saving to Excel...'
        scrape_state['progress'] = 95
        
        # Save to Excel
        output_path = os.path.join(DATA_DIR, 'output', 'amazon_products.xlsx')
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        save_to_excel(all_products_data, output_path)
        
        driver.quit()
        
        # Calculate stats
        total_reviews = sum(len(p.get('reviews', [])) for p in all_products_data)
        
        scrape_state['status'] = 'complete'
        scrape_state['message'] = f'Success! Scraped {len(all_products_data)} products, {total_reviews} reviews.'
        scrape_state['progress'] = 100
        scrape_state['result_file'] = output_path
        
    except Exception as e:
        scrape_state['status'] = 'error'
        scrape_state['message'] = f'Error: {str(e)}'
        scrape_state['progress'] = 0


@app.route('/run', methods=['POST'])
def run():
    """Start the scraping process."""
    global scrape_state
    
    if scrape_state['status'] == 'running':
        return jsonify({'success': False, 'error': 'Scraping already in progress'}), 400
    
    data = request.get_json()
    products = data.get('products', [])
    
    if not products:
        return jsonify({'success': False, 'error': 'No products provided'}), 400
    
    # Validate URLs
    valid_products = []
    for p in products:
        pl = p.get('product_link', '').strip()
        rl = p.get('review_link', '').strip()
        
        if pl and rl and 'amazon.' in pl and 'amazon.' in rl:
            valid_products.append({
                'product_link': pl,
                'review_link': rl
            })
            
    if not valid_products:
        return jsonify({'success': False, 'error': 'No valid Amazon links provided'}), 400
    
    # Reset state and start scraping
    scrape_state = {
        'status': 'running',
        'message': 'Initializing...',
        'progress': 0,
        'result_file': None
    }
    
    thread = threading.Thread(target=run_scraper, args=(valid_products,))
    thread.daemon = True
    thread.start()
    
    return jsonify({'success': True, 'message': 'Scraping started'})


@app.route('/status')
def status():
    """Get current scraping status."""
    response = dict(scrape_state)
    
    # Check if a result file exists (even if state was lost due to restart)
    if not response.get('result_file'):
        output_path = os.path.join(DATA_DIR, 'output', 'amazon_products.xlsx')
        if os.path.exists(output_path):
            response['has_result_file'] = True
    else:
        response['has_result_file'] = True
    
    return jsonify(response)


@app.route('/download')
def download():
    """Download the Excel result file."""
    # First check if we have a result file from current session
    result_file = scrape_state.get('result_file')
    
    # If not in state, check if there's a file in the output directory
    if not result_file:
        output_path = os.path.join(DATA_DIR, 'output', 'amazon_products.xlsx')
        if os.path.exists(output_path):
            result_file = output_path
    
    if not result_file or not os.path.exists(result_file):
        return jsonify({'error': 'No file available'}), 404
    
    return send_file(
        result_file,
        as_attachment=True,
        download_name='amazon_products.xlsx'
    )


@app.route('/reset', methods=['POST'])
def reset():
    """Reset the scraper state."""
    global scrape_state
    scrape_state = {
        'status': 'idle',
        'message': '',
        'progress': 0,
        'result_file': None
    }
    return jsonify({'success': True})


if __name__ == '__main__':
    # Create data directories
    os.makedirs(os.path.join(DATA_DIR, 'output'), exist_ok=True)
    
    # Run Flask app
    app.run(host='0.0.0.0', port=8080, debug=False)
