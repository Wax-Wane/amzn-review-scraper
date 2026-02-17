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

try:
    # Optional: only needed for macOS "extract from current Chrome session" feature.
    from chrome_cookies_macos import extract_amazon_cookies_macos, ChromeCookieExtractError
except Exception:
    extract_amazon_cookies_macos = None

    class ChromeCookieExtractError(RuntimeError):
        pass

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
    macOS-only: extract Amazon cookies from the current Chrome session/profile and save them as cookies.json.
    This avoids requiring users to manually export cookies.
    """
    if sys.platform != "darwin":
        return jsonify({'success': False, 'error': 'Cookie extraction is macOS-only (darwin).'}), 400
    if extract_amazon_cookies_macos is None:
        return jsonify({'success': False, 'error': 'Cookie extraction module not available in this runtime.'}), 500

    try:
        body = request.get_json(silent=True) or {}
        interactive = bool(body.get("interactive", False))

        # auto mode: sqlite+decrypt if possible, otherwise Selenium fallback.
        cookies = extract_amazon_cookies_macos(interactive=interactive)
        os.makedirs(DATA_DIR, exist_ok=True)
        cookies_path = os.path.join(DATA_DIR, 'cookies.json')
        with open(cookies_path, 'w') as f:
            json.dump(cookies, f, indent=2)

        return jsonify({
            'success': True,
            'message': f'Extracted {len(cookies)} cookies from Chrome',
        })
    except ChromeCookieExtractError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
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
        
        if pl and rl and 'amazon.com' in pl and 'amazon.com' in rl:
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
    return jsonify(scrape_state)


@app.route('/download')
def download():
    """Download the Excel result file."""
    if scrape_state['status'] != 'complete' or not scrape_state['result_file']:
        return jsonify({'error': 'No file available'}), 404
    
    return send_file(
        scrape_state['result_file'],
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
    app.run(host='0.0.0.0', port=5000, debug=False)
