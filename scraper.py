#!/usr/bin/env python3
"""
Amazon Product Scraper
Uses undetected-chromedriver to bypass bot detection.
Scrapes product name, top highlights, and reviews from Amazon product pages.
Reads product links and review links from link.csv.
Supports loading cookies from cookies.json for authenticated access.
"""

import os
import re
import csv
import json
import time
import random
import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException
from bs4 import BeautifulSoup
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill


# Configuration
TOTAL_REVIEWS_WANTED = 50
PAGES_TO_SCRAPE = 5
COOKIES_FILE = "/app/data/cookies.json"


def setup_driver():
    """Configure and return an undetected Chrome driver."""
    options = uc.ChromeOptions()
    options.add_argument("--headless=new")  # Use new headless mode
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1920,1080")
    
    # Create driver with undetected-chromedriver
    driver = uc.Chrome(
        options=options,
        driver_executable_path="/usr/bin/chromedriver",
        browser_executable_path="/usr/bin/google-chrome",
        version_main=None  # Auto-detect
    )
    driver.implicitly_wait(10)
    return driver


def load_cookies(driver, cookies_file):
    """Load cookies from JSON file into the browser session."""
    if not os.path.exists(cookies_file):
        print(f"  No cookies file found at {cookies_file}")
        return False
    
    try:
        with open(cookies_file, 'r') as f:
            cookies = json.load(f)
        
        # Add each cookie
        cookies_added = 0
        first_amazon_domain = None
        for cookie in cookies:
            try:
                # Get domain
                domain = cookie.get('domain', '.amazon.com')
                
                # Skip cookies for completely different domains (accept any Amazon domain)
                if 'amazon.' not in domain:
                    continue
                
                # Track the first valid Amazon domain for initial navigation
                if first_amazon_domain is None:
                    first_amazon_domain = domain
                
                # Normalize domain: convert www.amazon.* and .www.amazon.* to .amazon.*
                if domain.startswith('www.amazon.'):
                    domain = '.' + domain[4:]  # Remove 'www.' prefix and add leading dot
                elif domain.startswith('.www.amazon.'):
                    domain = domain[5:]  # Remove '.www.' prefix
                
                # Selenium requires name and value at minimum
                cookie_dict = {
                    'name': cookie.get('name'),
                    'value': cookie.get('value'),
                    'domain': domain,
                    'path': cookie.get('path', '/'),
                }
                
                # Add secure flag if present
                if cookie.get('secure'):
                    cookie_dict['secure'] = True
                
                # Skip if no value or placeholder
                if not cookie_dict['value'] or 'YOUR_' in cookie_dict['value']:
                    continue
                    
                driver.add_cookie(cookie_dict)
                cookies_added += 1
            except Exception as e:
                # Silently skip failed cookies (they're not all critical)
                pass
        
        print(f"  Loaded {cookies_added} cookies from {cookies_file}")
        return cookies_added > 0
        
    except Exception as e:
        print(f"  Error loading cookies: {e}")
        return False


def random_delay(min_sec=2, max_sec=5):
    """Add random delay to avoid detection."""
    time.sleep(random.uniform(min_sec, max_sec))


def get_product_name(soup):
    """Extract the product name."""
    try:
        # Primary: #productTitle
        title_elem = soup.find("span", {"id": "productTitle"})
        if title_elem:
            return title_elem.get_text(strip=True)
        
        # Fallback: title tag
        title_elem = soup.find("h1", id="title")
        if title_elem:
            span = title_elem.find("span", id="productTitle")
            if span:
                return span.get_text(strip=True)
            return title_elem.get_text(strip=True)
        
        # Another fallback: title element
        title_elem = soup.find("title")
        if title_elem:
            title = title_elem.get_text(strip=True)
            # Remove " - Amazon.com" suffix
            if " - Amazon.com" in title:
                title = title.replace(" - Amazon.com", "")
            if " : " in title:
                title = title.split(" : ")[0]
            return title
            
    except Exception as e:
        print(f"    Error extracting product name: {e}")
    
    return "Product name not found"


def get_top_highlights(soup):
    """Extract the top highlights/feature bullets."""
    highlights = []
    
    try:
        # Primary: Feature bullets
        feature_div = soup.find("div", {"id": "feature-bullets"})
        if feature_div:
            bullets = feature_div.find_all("li")
            for bullet in bullets:
                # Skip hidden elements
                span = bullet.find("span", class_="a-list-item")
                if span:
                    text = span.get_text(strip=True)
                    if text and len(text) > 5:
                        highlights.append(text)
        
        # Fallback: About this item section
        if not highlights:
            about_section = soup.find("div", {"id": "productDescription"})
            if about_section:
                paragraphs = about_section.find_all("p")
                for p in paragraphs:
                    text = p.get_text(strip=True)
                    if text:
                        highlights.append(text)
        
        # Another fallback: aplus modules
        if not highlights:
            aplus = soup.find("div", {"id": "aplus"})
            if aplus:
                texts = aplus.find_all("p")
                for p in texts[:5]:
                    text = p.get_text(strip=True)
                    if text and len(text) > 10:
                        highlights.append(text[:300])
                    
    except Exception as e:
        print(f"    Error extracting highlights: {e}")
    
    return highlights if highlights else ["No highlights found"]


def extract_review_data(review):
    """Extract data from a single review element."""
    review_data = {}
    
    # Rating
    rating_elem = review.find("i", {"data-hook": "review-star-rating"})
    if not rating_elem:
        rating_elem = review.find("i", {"data-hook": "cmps-review-star-rating"})
    if rating_elem:
        rating_text = rating_elem.get_text(strip=True)
        review_data["rating"] = rating_text.split()[0] if rating_text else "N/A"
    else:
        review_data["rating"] = "N/A"
    
    # Title - handle both link and span variations
    title_elem = review.find("a", {"data-hook": "review-title"})
    if not title_elem:
        title_elem = review.find("span", {"data-hook": "review-title"})
    if title_elem:
        # Get spans within the title
        spans = title_elem.find_all("span")
        for span in spans:
            text = span.get_text(strip=True)
            # Skip rating text like "5.0 out of 5 stars"
            if text and "out of" not in text and len(text) > 3:
                review_data["title"] = text
                break
        if "title" not in review_data:
            text = title_elem.get_text(strip=True)
            # Remove rating prefix if present
            if "out of 5 stars" in text:
                parts = text.split("out of 5 stars")
                if len(parts) > 1:
                    review_data["title"] = parts[1].strip()
                else:
                    review_data["title"] = text
            else:
                review_data["title"] = text
    else:
        review_data["title"] = "No title"
    
    # Review body
    body_elem = review.find("span", {"data-hook": "review-body"})
    if body_elem:
        # Get inner span if present
        inner_span = body_elem.find("span")
        if inner_span:
            review_data["body"] = inner_span.get_text(strip=True)
        else:
            review_data["body"] = body_elem.get_text(strip=True)
    else:
        review_data["body"] = "No content"
    
    # Location/date
    location_elem = review.find("span", {"data-hook": "review-date"})
    if location_elem:
        review_data["location"] = location_elem.get_text(strip=True)
    else:
        review_data["location"] = "N/A"
    
    # Reviewer name
    reviewer = review.find("span", class_="a-profile-name")
    if reviewer:
        review_data["reviewer"] = reviewer.get_text(strip=True)
    else:
        review_data["reviewer"] = "Anonymous"
    
    return review_data


def get_reviews_from_soup(soup):
    """Extract all reviews from a BeautifulSoup page."""
    reviews = []
    
    # Try data-hook="review" - can be div or li elements
    review_elements = soup.find_all(attrs={"data-hook": "review"})
    
    # Also try data-hook="cmps-review" (compact reviews)
    if not review_elements:
        review_elements = soup.find_all(attrs={"data-hook": "cmps-review"})
    
    # Also try the reviews container
    if not review_elements:
        review_container = soup.find("div", id="cm-cr-dp-review-list")
        if review_container:
            review_elements = review_container.find_all(class_="review")
    
    # Fallback: find elements with customer_review in id
    if not review_elements:
        review_elements = soup.find_all(id=re.compile("customer_review"))
    
    print(f"      Found {len(review_elements)} review elements in DOM")
    
    for review in review_elements:
        try:
            review_data = extract_review_data(review)
            
            # Basic validation - must have at least a body or title
            if review_data.get("body") != "No content" or review_data.get("title") != "No title":
                reviews.append(review_data)
        except Exception as e:
            print(f"      Error parsing review: {e}")
            continue
    
    return reviews


def extract_asin_from_url(url):
    """Extract ASIN from various Amazon URL formats."""
    patterns = [
        r'/dp/([A-Z0-9]{10})',
        r'/gp/product/([A-Z0-9]{10})',
        r'/product-reviews/([A-Z0-9]{10})',
        r'/product/([A-Z0-9]{10})',
    ]
    for pattern in patterns:
        match = re.search(pattern, url, re.IGNORECASE)
        if match:
            return match.group(1).upper()
    return None


def extract_asin_from_page(soup):
    """Extract ASIN from the product page HTML."""
    # Try data attributes
    asin_elem = soup.find(attrs={"data-asin": True})
    if asin_elem and asin_elem.get("data-asin"):
        asin = asin_elem.get("data-asin")
        if len(asin) == 10:
            return asin
    
    # Try input field
    input_elem = soup.find("input", {"name": "ASIN"})
    if input_elem:
        return input_elem.get("value", "")
    
    return None


def scrape_reviews_from_pages(driver, review_base_url, max_pages=PAGES_TO_SCRAPE):
    """Try to scrape reviews from dedicated review pages using click-based pagination."""
    all_reviews = []
    
    # Start by loading the review page
    print(f"    Loading review page: {review_base_url[:70]}...")
    driver.get(review_base_url)
    time.sleep(3)
    
    # Check if we're blocked by sign-in
    if "ap/signin" in driver.current_url or "ap/cvf" in driver.current_url:
        print(f"    Blocked by sign-in")
        return all_reviews
    
    for page_num in range(1, max_pages + 1):
        if len(all_reviews) >= TOTAL_REVIEWS_WANTED:
            break
            
        try:
            print(f"    Page {page_num}: Extracting reviews...")
            
            soup = BeautifulSoup(driver.page_source, "lxml")
            
            # Check for captcha or other blocks
            if soup.find("form", action="/errors/validateCaptcha"):
                print(f"    Page {page_num}: CAPTCHA detected")
                return all_reviews
            
            page_reviews = get_reviews_from_soup(soup)
            
            # Deduplicate
            added = 0
            for review in page_reviews:
                is_duplicate = any(
                    r.get("title") == review.get("title") and 
                    r.get("body", "")[:100] == review.get("body", "")[:100]
                    for r in all_reviews
                )
                if not is_duplicate:
                    all_reviews.append(review)
                    added += 1
            
            print(f"    Page {page_num}: Found {added} new reviews (Total: {len(all_reviews)})")
            
            if added == 0 and page_num > 1:
                print(f"    No new reviews found, stopping pagination")
                break
            
            # Check if we have enough reviews
            if len(all_reviews) >= TOTAL_REVIEWS_WANTED:
                print(f"    Reached target of {TOTAL_REVIEWS_WANTED} reviews")
                break
            
            # Try to click "Next page" button for next iteration
            if page_num < max_pages:
                try:
                    # Look for the "Next page" link (li.a-last a)
                    next_button = driver.find_element(By.CSS_SELECTOR, "li.a-last a")
                    if next_button:
                        print(f"    Clicking 'Next page' button...")
                        next_button.click()
                        time.sleep(3)  # Wait for next page to load
                    else:
                        print(f"    No 'Next page' button found")
                        break
                except Exception as e:
                    # Also try alternative selector
                    try:
                        next_button = driver.find_element(By.XPATH, "//a[contains(text(), 'Next page')]")
                        print(f"    Clicking 'Next page' button (alt)...")
                        next_button.click()
                        time.sleep(3)
                    except:
                        print(f"    Could not find 'Next page' button: {e}")
                        break
            
        except Exception as e:
            print(f"    Error on page {page_num}: {e}")
            continue
    
    return all_reviews


def scrape_product(driver, product_url, review_url):
    """Scrape a single product page and its reviews."""
    print(f"\n{'='*60}")
    print(f"Scraping product: {product_url[:70]}...")
    
    result = {
        "product_url": product_url,
        "review_url": review_url,
        "name": "Error loading product",
        "highlights": ["Error loading highlights"],
        "reviews": []
    }
    
    try:
        # Load product page
        print("  Loading product page...")
        driver.get(product_url)
        random_delay(5, 8)
        
        # Wait for page load - try multiple selectors
        loaded = False
        for selector in ["#productTitle", "#title", "h1"]:
            try:
                WebDriverWait(driver, 10).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, selector))
                )
                loaded = True
                print(f"  Page loaded (found {selector})")
                break
            except TimeoutException:
                continue
        
        if not loaded:
            print("  Warning: Page may not have fully loaded")
        
        # Scroll down aggressively to load reviews section (lazy loaded, needs ~18K pixels)
        print("  Scrolling to load full page (this may take a few seconds)...")
        total_scroll = 0
        scroll_step = 3000
        for i in range(8):
            driver.execute_script(f"window.scrollBy(0, {scroll_step});")
            total_scroll += scroll_step
            time.sleep(0.8)
        
        print(f"  Scrolled {total_scroll} pixels")
        
        # Wait for lazy-loaded content
        time.sleep(2)
        
        # Try to scroll to reviews section specifically
        try:
            reviews_section = driver.find_element(By.ID, "reviewsMedley")
            driver.execute_script("arguments[0].scrollIntoView(true);")
            time.sleep(1)
            print("  Found and scrolled to reviewsMedley section")
        except:
            print("  reviewsMedley not found, trying alternative scroll...")
            # Scroll to bottom then back up
            driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
            time.sleep(2)
            driver.execute_script("window.scrollTo(0, document.body.scrollHeight * 0.6);")
            time.sleep(1)
        
        # Parse the page after scrolling
        soup = BeautifulSoup(driver.page_source, "lxml")
        
        # Debug: Check page content
        page_title = soup.find("title")
        if page_title:
            print(f"  Page title: {page_title.get_text()[:60]}...")
        
        # Extract ASIN from page (use this instead of URL for reviews)
        page_asin = extract_asin_from_page(soup) or extract_asin_from_url(product_url)
        url_asin = extract_asin_from_url(review_url)
        
        print(f"  Product ASIN: {page_asin}")
        if page_asin != url_asin:
            print(f"  Note: Review URL has different ASIN ({url_asin}), using product ASIN")
        
        # Extract product name
        product_name = get_product_name(soup)
        result["name"] = product_name
        print(f"  Product: {product_name[:60]}...")
        
        # Extract highlights
        highlights = get_top_highlights(soup)
        result["highlights"] = highlights
        print(f"  Found {len(highlights)} highlights")
        
        # Get reviews from product page first
        print("  Getting reviews from product page...")
        product_page_reviews = get_reviews_from_soup(soup)
        print(f"  Found {len(product_page_reviews)} reviews on product page")
        
        all_reviews = list(product_page_reviews)
        
        # If we need more reviews, try the reviews page using the provided review URL
        if len(all_reviews) < TOTAL_REVIEWS_WANTED and review_url:
            print(f"  Attempting to get more reviews from review pages (pages 1-5)...")
            more_reviews = scrape_reviews_from_pages(driver, review_url)
            
            # Deduplicate
            for review in more_reviews:
                is_duplicate = any(
                    r.get("title") == review.get("title") and 
                    r.get("body", "")[:100] == review.get("body", "")[:100]
                    for r in all_reviews
                )
                if not is_duplicate:
                    all_reviews.append(review)
        
        result["reviews"] = all_reviews[:TOTAL_REVIEWS_WANTED]
        print(f"  Total reviews collected: {len(result['reviews'])}")
        
    except Exception as e:
        print(f"Error scraping product: {e}")
        import traceback
        traceback.print_exc()
    
    return result


def save_to_excel(products, output_path):
    """Save scraped data to an Excel file."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Amazon Products"
    
    # Styles
    header_font = Font(bold=True, color="FFFFFF", size=12)
    header_fill = PatternFill(start_color="2C3E50", end_color="2C3E50", fill_type="solid")
    wrap_alignment = Alignment(wrap_text=True, vertical="top")
    
    # Headers
    headers = ["Product Name", "Product URL", "Top Highlights", "Reviews"]
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
    
    # Set column widths
    ws.column_dimensions["A"].width = 50
    ws.column_dimensions["B"].width = 40
    ws.column_dimensions["C"].width = 60
    ws.column_dimensions["D"].width = 100
    
    # Add data
    row = 2
    for product in products:
        ws.cell(row=row, column=1, value=product["name"]).alignment = wrap_alignment
        ws.cell(row=row, column=2, value=product["product_url"]).alignment = wrap_alignment
        
        # Format highlights
        highlights_text = "\n\n".join([f"• {h}" for h in product["highlights"]])
        ws.cell(row=row, column=3, value=highlights_text).alignment = wrap_alignment
        
        # Format reviews
        reviews_text = ""
        for i, review in enumerate(product["reviews"], 1):
            reviews_text += f"Review {i}:\n"
            reviews_text += f"Reviewer: {review.get('reviewer', 'Anonymous')}\n"
            reviews_text += f"Rating: {review.get('rating', 'N/A')}\n"
            reviews_text += f"Title: {review.get('title', 'N/A')}\n"
            reviews_text += f"Content: {review.get('body', 'N/A')}\n"
            reviews_text += f"Date/Location: {review.get('location', 'N/A')}\n"
            reviews_text += "-" * 40 + "\n\n"
        
        if not reviews_text:
            reviews_text = "No reviews found"
        
        ws.cell(row=row, column=4, value=reviews_text).alignment = wrap_alignment
        
        # Set row height
        ws.row_dimensions[row].height = 500
        
        row += 1
    
    # Freeze header row
    ws.freeze_panes = "A2"
    
    # Save
    wb.save(output_path)
    print(f"\n✅ Data saved to: {output_path}")


def read_csv_links(csv_path):
    """Read product and review links from CSV file."""
    links = []
    
    with open(csv_path, 'r', newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f, skipinitialspace=True)
        for row in reader:
            product_link = row.get('product_link', '').strip()
            review_link = row.get('review_link', '').strip()
            
            if product_link and review_link:
                links.append({
                    'product_link': product_link,
                    'review_link': review_link
                })
    
    return links


def main():
    """Main entry point."""
    # Paths
    input_file = "/app/data/link.csv"
    output_dir = "/app/data/output"
    output_file = os.path.join(output_dir, "amazon_products.xlsx")
    
    # Create output directory if it doesn't exist
    os.makedirs(output_dir, exist_ok=True)
    
    # Read URLs from CSV file
    print("="*60)
    print("AMAZON PRODUCT SCRAPER (Undetected Chrome)")
    print("="*60)
    print("Reading URLs from link.csv...")
    
    if not os.path.exists(input_file):
        print(f"Error: {input_file} not found!")
        return
    
    links = read_csv_links(input_file)
    
    if not links:
        print("No valid product/review link pairs found in link.csv!")
        return
    
    print(f"Found {len(links)} product(s) to scrape")
    
    # Initialize driver
    print("Starting Undetected Chrome driver...")
    driver = setup_driver()
    
    # Must navigate to Amazon first before loading cookies (domain requirement)
    # Detect domain from cookies file if available
    initial_domain = "amazon.com"
    try:
        with open(COOKIES_FILE, 'r') as f:
            cookies_data = json.load(f)
            for cookie in cookies_data:
                domain = cookie.get('domain', '')
                if 'amazon.' in domain:
                    # Clean up domain (remove leading www. or .www.)
                    if domain.startswith('.'):
                        domain = domain[1:]
                    if domain.startswith('www.'):
                        domain = domain[4:]
                    initial_domain = domain
                    break
    except Exception:
        pass
    
    print(f"Navigating to https://www.{initial_domain} first...")
    driver.get(f"https://www.{initial_domain}")
    time.sleep(2)
    
    # Load cookies if available
    print("Checking for cookies...")
    cookies_loaded = load_cookies(driver, COOKIES_FILE)
    if cookies_loaded:
        print("Cookies loaded - authenticated session enabled")
        # Refresh page to apply cookies
        driver.refresh()
        time.sleep(2)
    else:
        print("No cookies loaded - running without authentication")
    
    try:
        # Scrape each product
        products = []
        for i, link_pair in enumerate(links, 1):
            print(f"\n[{i}/{len(links)}] Processing product...")
            product_data = scrape_product(
                driver, 
                link_pair['product_link'], 
                link_pair['review_link']
            )
            products.append(product_data)
            random_delay(2, 4)
        
        # Save to Excel
        save_to_excel(products, output_file)
        
    finally:
        driver.quit()
        print("\n" + "="*60)
        print("Scraping complete!")
        print("="*60)


if __name__ == "__main__":
    main()
