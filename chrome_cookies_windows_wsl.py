import base64
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
from typing import Optional


class WindowsCookieExtractError(RuntimeError):
    pass


def _is_wsl() -> bool:
    if os.environ.get("WSL_INTEROP") or os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        with open("/proc/version", "r") as f:
            v = f.read().lower()
        return "microsoft" in v or "wsl" in v
    except Exception:
        return False


def _powershell_b64_dpapi_unprotect(b64_blob: str) -> bytes:
    """
    Decrypt a DPAPI blob (base64) using Windows CurrentUser scope via PowerShell.
    Intended to be called from WSL where powershell.exe is available.
    """
    # Keep this as a single command; avoid quoting issues by passing b64 as a literal.
    script = (
        "$b=[Convert]::FromBase64String('{b64}');"
        "$p=[System.Security.Cryptography.ProtectedData]::Unprotect($b,$null,"
        "[System.Security.Cryptography.DataProtectionScope]::CurrentUser);"
        "[Convert]::ToBase64String($p)"
    ).format(b64=b64_blob)

    cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise WindowsCookieExtractError(
            f"DPAPI decrypt failed (powershell.exe exit {p.returncode}): {p.stderr.strip() or p.stdout.strip()}"
        )
    out = (p.stdout or "").strip()
    if not out:
        raise WindowsCookieExtractError("DPAPI decrypt returned empty output.")
    return base64.b64decode(out)


def _powershell_env(var: str) -> str:
    cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", f"$env:{var}"]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise WindowsCookieExtractError(
            f"Failed to read Windows env {var} (exit {p.returncode}): {p.stderr.strip() or p.stdout.strip()}"
        )
    return (p.stdout or "").strip()


def _winpath_to_wslpath(win_path: str) -> str:
    # Expect something like C:\Users\name\...
    wp = win_path.strip().replace("\\", "/")
    if len(wp) >= 2 and wp[1] == ":":
        drive = wp[0].lower()
        rest = wp[2:].lstrip("/")
        return f"/mnt/{drive}/{rest}"
    return wp


def _default_windows_chrome_user_data_dir_wsl() -> str:
    localappdata = _powershell_env("LOCALAPPDATA")
    return _winpath_to_wslpath(os.path.join(localappdata, "Google", "Chrome", "User Data"))


def _pick_paths(profile: Optional[str], user_data_dir: Optional[str]):
    profile = profile or os.environ.get("CHROME_PROFILE") or "Default"
    user_data_dir = user_data_dir or os.environ.get("WIN_CHROME_USER_DATA_DIR") or _default_windows_chrome_user_data_dir_wsl()

    local_state = os.path.join(user_data_dir, "Local State")
    if not os.path.exists(local_state):
        raise WindowsCookieExtractError(f"Windows Chrome 'Local State' not found at: {local_state}")

    cookie_db_candidates = [
        os.path.join(user_data_dir, profile, "Network", "Cookies"),
        os.path.join(user_data_dir, profile, "Cookies"),
    ]
    cookie_db = next((p for p in cookie_db_candidates if os.path.exists(p)), None)
    if not cookie_db:
        raise WindowsCookieExtractError(
            f"Chrome cookie DB not found for profile '{profile}'. Tried: {cookie_db_candidates}"
        )

    return profile, user_data_dir, local_state, cookie_db


def _load_master_key(local_state_path: str) -> bytes:
    with open(local_state_path, "r", encoding="utf-8") as f:
        ls = json.load(f)

    os_crypt = ls.get("os_crypt") or {}
    enc_key_b64 = os_crypt.get("encrypted_key")
    if not enc_key_b64:
        raise WindowsCookieExtractError("Missing Local State os_crypt.encrypted_key.")

    enc_key = base64.b64decode(enc_key_b64)
    # Windows "encrypted_key" is typically b"DPAPI" + dpapi_blob
    if enc_key.startswith(b"DPAPI"):
        dpapi_blob = enc_key[5:]
    else:
        dpapi_blob = enc_key

    decrypted = _powershell_b64_dpapi_unprotect(base64.b64encode(dpapi_blob).decode("ascii"))
    if not decrypted:
        raise WindowsCookieExtractError("Decrypted master key is empty.")
    return decrypted


def _decrypt_cookie_value(master_key: bytes, encrypted_value: bytes) -> Optional[str]:
    if not encrypted_value:
        return None

    ev = encrypted_value
    if isinstance(ev, memoryview):
        ev = ev.tobytes()

    # AES-GCM cookies: b"v10" or b"v11" + nonce(12) + ciphertext+tag(16)
    if ev.startswith(b"v10") or ev.startswith(b"v11"):
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except Exception:
            return None
        ev = ev[3:]
        if len(ev) < 12 + 16:
            return None
        nonce = ev[:12]
        ct_and_tag = ev[12:]
        try:
            return AESGCM(master_key).decrypt(nonce, ct_and_tag, None).decode("utf-8", errors="replace")
        except Exception:
            return None

    # Legacy DPAPI blob stored directly as encrypted_value
    try:
        pt = _powershell_b64_dpapi_unprotect(base64.b64encode(ev).decode("ascii"))
        return pt.decode("utf-8", errors="replace")
    except Exception:
        return None


def extract_amazon_cookies_windows_wsl(profile: str = None, user_data_dir: str = None, limit: int = None):
    """
    WSL-only: extract amazon.com cookies from Windows Chrome profile.

    Reads Windows Chrome cookie DB (SQLite) from /mnt/c/..., decrypts the master key via DPAPI
    using powershell.exe, and decrypts cookie values in WSL using AES-GCM.
    """
    if not _is_wsl():
        raise WindowsCookieExtractError("This extractor is intended to run under WSL.")

    profile, user_data_dir, local_state, cookie_db = _pick_paths(profile, user_data_dir)
    master_key = _load_master_key(local_state)

    with tempfile.TemporaryDirectory() as td:
        db_copy = os.path.join(td, "Cookies")
        shutil.copy2(cookie_db, db_copy)
        conn = sqlite3.connect(db_copy)
        try:
            cur = conn.cursor()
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
            cookie_val = _decrypt_cookie_value(master_key, encrypted_value) or ""
        if not cookie_val:
            continue

        out = {
            "name": name,
            "value": cookie_val,
            "domain": host_key,
            "path": path or "/",
        }
        if is_secure:
            out["secure"] = True

        # Convert Chrome microseconds since 1601 to Unix seconds.
        if expires_utc:
            epoch_delta_seconds = 11644473600
            expiry = int(expires_utc / 1_000_000 - epoch_delta_seconds)
            if expiry > 0:
                out["expiry"] = expiry

        cookies.append(out)
        if limit and len(cookies) >= limit:
            break

    if not cookies:
        raise WindowsCookieExtractError(
            f"No Amazon cookies found for profile '{profile}' in Windows Chrome user data dir: {user_data_dir}"
        )

    return cookies
