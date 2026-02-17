import ctypes
import ctypes.util
import hashlib
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
from datetime import datetime, timezone


class ChromeCookieExtractError(RuntimeError):
    pass


def _darwin_only():
    if os.uname().sysname != "Darwin":
        raise ChromeCookieExtractError("macOS-only feature (Darwin required).")


def _run_security_find_chrome_password():
    """
    Return the "Chrome Safe Storage" password from macOS Keychain.
    This may trigger a Keychain prompt on first use.
    """
    # Note: passing -a can be brittle across setups; omit it and let Keychain resolve.
    cmd = ["security", "find-generic-password", "-w", "-s", "Chrome Safe Storage"]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise ChromeCookieExtractError(
            "Failed to read 'Chrome Safe Storage' from Keychain. "
            f"security exited {p.returncode}: {p.stderr.strip() or p.stdout.strip()}"
        )
    password = (p.stdout or "").strip()
    if not password:
        raise ChromeCookieExtractError("Empty 'Chrome Safe Storage' password returned from Keychain.")
    return password


def _derive_key_mac(password: str) -> bytes:
    # Chrome on macOS derives an AES-128 key using PBKDF2-HMAC-SHA1.
    return hashlib.pbkdf2_hmac(
        "sha1",
        password.encode("utf-8"),
        b"saltysalt",
        1003,
        dklen=16,
    )


def _load_commoncrypto():
    # CommonCrypto is available on macOS; load it via known paths / discovery.
    candidates = []
    found = ctypes.util.find_library("CommonCrypto")
    if found:
        candidates.append(found)
    # CommonCrypto is typically here.
    candidates.append("/usr/lib/system/libcommonCrypto.dylib")

    last_err = None
    for path in candidates:
        try:
            return ctypes.CDLL(path)
        except Exception as e:
            last_err = e
            continue
    raise ChromeCookieExtractError(f"Unable to load CommonCrypto for AES decryption: {last_err}")


def _aes_128_cbc_pkcs7_decrypt_commoncrypto(key: bytes, iv: bytes, ciphertext: bytes) -> bytes:
    cc = _load_commoncrypto()

    # int CCCrypt(
    #   CCOperation op, CCAlgorithm alg, CCOptions options,
    #   const void *key, size_t keyLength, const void *iv,
    #   const void *dataIn, size_t dataInLength,
    #   void *dataOut, size_t dataOutAvailable,
    #   size_t *dataOutMoved);
    CCCrypt = cc.CCCrypt
    CCCrypt.argtypes = [
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    CCCrypt.restype = ctypes.c_int32

    kCCDecrypt = 1
    kCCAlgorithmAES = 0
    kCCOptionPKCS7Padding = 0x0001
    kCCBlockSizeAES128 = 16
    kCCSuccess = 0

    out_buf_len = len(ciphertext) + kCCBlockSizeAES128
    out_buf = ctypes.create_string_buffer(out_buf_len)
    out_moved = ctypes.c_size_t(0)

    status = CCCrypt(
        kCCDecrypt,
        kCCAlgorithmAES,
        kCCOptionPKCS7Padding,
        ctypes.c_char_p(key),
        len(key),
        ctypes.c_char_p(iv),
        ctypes.c_char_p(ciphertext),
        len(ciphertext),
        out_buf,
        out_buf_len,
        ctypes.byref(out_moved),
    )
    if status != kCCSuccess:
        raise ChromeCookieExtractError(f"AES decrypt failed (CommonCrypto status={status}).")

    return out_buf.raw[: out_moved.value]


def _chrome_time_to_unix_seconds(expires_utc: int):
    """
    Chrome stores times as microseconds since 1601-01-01 UTC.
    Selenium wants 'expiry' as unix seconds since 1970-01-01 UTC.
    """
    if not expires_utc:
        return None
    # Compute directly using seconds between epochs.
    # 1601-01-01 to 1970-01-01 in seconds:
    epoch_delta_seconds = 11644473600
    return int(expires_utc / 1_000_000 - epoch_delta_seconds)


def _candidate_cookie_db_paths(user_data_dir: str, profile: str):
    # Chrome moved cookies DB under Network/ for newer versions.
    return [
        os.path.join(user_data_dir, profile, "Network", "Cookies"),
        os.path.join(user_data_dir, profile, "Cookies"),
    ]


def _default_user_data_dir():
    return os.path.expanduser("~/Library/Application Support/Google/Chrome")


def _pick_cookie_db(profile: str = None, user_data_dir: str = None):
    user_data_dir = user_data_dir or os.environ.get("CHROME_USER_DATA_DIR") or _default_user_data_dir()
    profile = profile or os.environ.get("CHROME_PROFILE") or "Default"

    # If the requested profile doesn't exist, try to auto-discover.
    paths = _candidate_cookie_db_paths(user_data_dir, profile)
    for p in paths:
        if os.path.exists(p):
            return p, profile, user_data_dir

    # Auto-discover profiles (Default + Profile N)
    try:
        entries = sorted(os.listdir(user_data_dir))
    except FileNotFoundError:
        raise ChromeCookieExtractError(f"Chrome user data dir not found: {user_data_dir}")

    candidates = []
    if "Default" in entries:
        candidates.append("Default")
    candidates.extend([e for e in entries if e.startswith("Profile ")])

    for prof in candidates:
        for p in _candidate_cookie_db_paths(user_data_dir, prof):
            if os.path.exists(p):
                return p, prof, user_data_dir

    raise ChromeCookieExtractError(
        f"Chrome cookie DB not found under {user_data_dir} for profile '{profile}'."
    )


def extract_amazon_cookies_macos(profile: str = None, user_data_dir: str = None, limit: int = None, interactive: bool = False):
    """
    Extract Amazon cookies from the current macOS Chrome profile and return them in Selenium JSON format.

    Strategy:
    - Try direct SQLite + decrypt first (fast, no browser launch).
    - If Keychain/decrypt fails (common in locked-down environments / Chrome changes),
      fall back to launching a temporary Chrome instance via Selenium to read cookies
      in plaintext (Chrome handles decryption internally).
    """
    _darwin_only()

    cookie_db_path, picked_profile, picked_user_data_dir = _pick_cookie_db(profile=profile, user_data_dir=user_data_dir)

    # Copy DB because Chrome may keep it locked.
    with tempfile.TemporaryDirectory() as td:
        db_copy = os.path.join(td, "Cookies")
        shutil.copy2(cookie_db_path, db_copy)

        key = None
        iv = b" " * 16
        try:
            password = _run_security_find_chrome_password()
            key = _derive_key_mac(password)
        except Exception:
            # We'll fall back to Selenium below.
            key = None

        conn = sqlite3.connect(db_copy)
        try:
            cur = conn.cursor()
            # Avoid false positives like notamazon.com:
            params = ("amazon.com", "%.amazon.com")
            q = """
                SELECT host_key, name, path, is_secure, expires_utc, value, encrypted_value
                FROM cookies
                WHERE host_key = ? OR host_key LIKE ?
            """
            cur.execute(q, params)
            rows = cur.fetchall()
        finally:
            conn.close()

    cookies = []
    for (host_key, name, path, is_secure, expires_utc, value, encrypted_value) in rows:
        if not name:
            continue
        cookie_val = value or ""
        if not cookie_val:
            if encrypted_value and key is not None:
                ev = encrypted_value
                if isinstance(ev, memoryview):
                    ev = ev.tobytes()
                if ev.startswith(b"v10") or ev.startswith(b"v11"):
                    ev = ev[3:]
                try:
                    cookie_val = _aes_128_cbc_pkcs7_decrypt_commoncrypto(key, iv, ev).decode("utf-8", errors="replace")
                except Exception:
                    continue
        if not cookie_val:
            continue

        c = {
            "name": name,
            "value": cookie_val,
            "domain": host_key,
            "path": path or "/",
        }
        if is_secure:
            c["secure"] = True

        expiry = _chrome_time_to_unix_seconds(expires_utc or 0)
        if expiry and expiry > 0:
            c["expiry"] = expiry

        cookies.append(c)
        if limit and len(cookies) >= limit:
            break

    # If we couldn't derive a key, the SQLite path will miss most auth cookies.
    # Prefer the Selenium fallback in that case.
    if cookies and key is not None:
        return cookies

    # Fallback: use Selenium to fetch cookies (plaintext) from a temporary Chrome instance.
    return extract_amazon_cookies_via_selenium_macos(
        profile=picked_profile,
        user_data_dir=picked_user_data_dir,
        limit=limit,
        interactive=interactive,
    )

def extract_amazon_cookies_via_selenium_macos(profile: str = None, user_data_dir: str = None, limit: int = None, interactive: bool = False):
    """
    Use Selenium to launch Chrome against the user's profile data (copied to a temp dir)
    and read cookies via WebDriver APIs.

    This avoids needing to decrypt the cookie DB ourselves.
    """
    _darwin_only()

    # Lazy import so environments without selenium can still import this module.
    try:
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options as ChromeOptions
    except Exception as e:
        raise ChromeCookieExtractError(f"Selenium is required for the fallback extractor: {e}")

    user_data_dir = user_data_dir or os.environ.get("CHROME_USER_DATA_DIR") or _default_user_data_dir()
    profile = profile or os.environ.get("CHROME_PROFILE") or "Default"

    # Prepare a minimal user-data-dir copy to avoid "profile in use" errors.
    with tempfile.TemporaryDirectory() as td:
        tmp_user_data = os.path.join(td, "ChromeUserData")
        os.makedirs(tmp_user_data, exist_ok=True)

        # Copy Local State if present (harmless even if unused).
        src_local_state = os.path.join(user_data_dir, "Local State")
        if os.path.exists(src_local_state):
            shutil.copy2(src_local_state, os.path.join(tmp_user_data, "Local State"))

        # Copy the profile cookies DB.
        src_profile_dir = os.path.join(user_data_dir, profile)
        dst_profile_dir = os.path.join(tmp_user_data, profile)
        os.makedirs(dst_profile_dir, exist_ok=True)

        for rel in ["Cookies", "Cookies-journal", os.path.join("Network", "Cookies"), os.path.join("Network", "Cookies-journal")]:
            src = os.path.join(src_profile_dir, rel)
            if os.path.exists(src):
                dst = os.path.join(dst_profile_dir, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)

        opts = ChromeOptions()
        # Default to headless to avoid popping a window from the server process.
        if not interactive:
            opts.add_argument("--headless=new")
        opts.add_argument("--no-first-run")
        opts.add_argument("--no-default-browser-check")
        opts.add_argument("--disable-gpu")
        opts.add_argument("--window-size=1280,900")
        opts.add_argument(f"--user-data-dir={tmp_user_data}")
        opts.add_argument(f"--profile-directory={profile}")

        try:
            driver = webdriver.Chrome(options=opts)
        except Exception as e:
            raise ChromeCookieExtractError(
                "Failed to start Chrome via Selenium. "
                "If you're running inside Docker, this won't be able to access your macOS Chrome session. "
                f"Underlying error: {e}"
            )

        try:
            driver.get("https://www.amazon.com/")
            # Let the initial navigation settle; cookie jar population is async.
            time.sleep(2)
            raw = driver.get_cookies()
        finally:
            try:
                driver.quit()
            except Exception:
                pass

    cookies = []
    for c in raw:
        dom = c.get("domain") or ".amazon.com"
        if "amazon.com" not in dom:
            continue
        out = {
            "name": c.get("name"),
            "value": c.get("value"),
            "domain": dom,
            "path": c.get("path") or "/",
        }
        if c.get("secure"):
            out["secure"] = True
        if c.get("expiry"):
            out["expiry"] = int(c["expiry"])
        cookies.append(out)
        if limit and len(cookies) >= limit:
            break

    if not cookies:
        raise ChromeCookieExtractError(
            f"No Amazon cookies were returned by Selenium for profile '{profile}'. "
            "If you're not logged into Amazon in that profile, try again after logging in, "
            "or run extraction in interactive mode."
        )

    return cookies


def _cli():
    import argparse
    import json

    p = argparse.ArgumentParser(
        description="macOS-only: extract amazon.com cookies from your local Chrome profile into Selenium cookies.json format."
    )
    p.add_argument("--out", default="cookies.json", help="Output path (default: ./cookies.json)")
    p.add_argument("--profile", default=None, help="Chrome profile directory name (e.g. 'Default', 'Profile 2')")
    p.add_argument("--user-data-dir", default=None, help="Chrome user data dir (default: ~/Library/Application Support/Google/Chrome)")
    p.add_argument("--limit", type=int, default=None, help="Max cookies to write")
    p.add_argument(
        "--interactive",
        action="store_true",
        help="Launch visible Chrome (not headless) for Selenium fallback. Useful if headless doesn't load cookies.",
    )

    args = p.parse_args()
    cookies = extract_amazon_cookies_macos(
        profile=args.profile,
        user_data_dir=args.user_data_dir,
        limit=args.limit,
        interactive=args.interactive,
    )

    out_path = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w") as f:
        json.dump(cookies, f, indent=2)

    # Do not print cookie contents.
    print(f"Wrote {len(cookies)} cookies to {out_path}")


if __name__ == "__main__":
    _cli()
