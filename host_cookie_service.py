#!/usr/bin/env python3
"""
Host-side cookie extraction service (macOS only).

Why this exists:
- When you run the web UI in Docker, the server runs on Linux, so it cannot access
  your macOS Chrome profile/Keychain.
- Your browser (on macOS) can call a localhost port that is served by a host process.

Run:
  python3 host_cookie_service.py --port 5123 --out ./cookies.json
"""

import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import platform

from chrome_cookies_macos import extract_amazon_cookies_macos, ChromeCookieExtractError

try:
    from chrome_cookies_windows_wsl import extract_amazon_cookies_windows_wsl, WindowsCookieExtractError
except Exception:
    extract_amazon_cookies_windows_wsl = None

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


def _extract_any_host(body: dict):
    interactive = bool(body.get("interactive", False))
    profile = body.get("profile") or None
    user_data_dir = body.get("user_data_dir") or None
    limit = body.get("limit") or None

    if platform.system() == "Darwin":
        return extract_amazon_cookies_macos(
            profile=profile,
            user_data_dir=user_data_dir,
            limit=limit,
            interactive=interactive,
        )

    if _is_wsl():
        # In WSL, this extracts from Windows Chrome (via /mnt/c + powershell.exe).
        if extract_amazon_cookies_windows_wsl is None:
            raise WindowsCookieExtractError(
                "Windows/WSL extractor not available. Ensure host venv has required modules installed (see host_requirements.txt)."
            )
        return extract_amazon_cookies_windows_wsl(
            profile=profile,
            user_data_dir=user_data_dir,
            limit=limit,
        )

    raise RuntimeError("Host cookie extraction supported on macOS or Windows via WSL only.")


def _json_response(handler: BaseHTTPRequestHandler, code: int, payload: dict, allow_origin: str):
    data = json.dumps(payload).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Access-Control-Allow-Origin", allow_origin)
    handler.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
    handler.send_header("Access-Control-Allow-Headers", "Content-Type")
    handler.end_headers()
    handler.wfile.write(data)


class Handler(BaseHTTPRequestHandler):
    server_version = "HostCookieService/1.0"

    def do_OPTIONS(self):
        _json_response(self, 200, {"success": True}, self.server.allow_origin)

    def do_POST(self):
        if self.path != "/extract-cookies":
            _json_response(self, 404, {"success": False, "error": "Not found"}, self.server.allow_origin)
            return

        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            body = {}

        try:
            cookies = _extract_any_host(body)
            out_path = os.path.abspath(self.server.out_path)
            os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
            with open(out_path, "w") as f:
                json.dump(cookies, f, indent=2)

            _json_response(
                self,
                200,
                {"success": True, "message": f"Extracted {len(cookies)} cookies into {out_path}", "count": len(cookies)},
                self.server.allow_origin,
            )
        except ChromeCookieExtractError as e:
            _json_response(self, 400, {"success": False, "error": str(e)}, self.server.allow_origin)
        except WindowsCookieExtractError as e:
            _json_response(self, 400, {"success": False, "error": str(e)}, self.server.allow_origin)
        except Exception as e:
            _json_response(self, 500, {"success": False, "error": str(e)}, self.server.allow_origin)

    def log_message(self, fmt, *args):
        # Keep output minimal; this may be run in a terminal alongside docker logs.
        return


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5123)
    ap.add_argument("--out", dest="out_path", default="./cookies.json")
    ap.add_argument("--allow-origin", default="http://localhost:8080")
    args = ap.parse_args()

    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    httpd.out_path = args.out_path
    httpd.allow_origin = args.allow_origin

    print(f"Host cookie service listening on http://{args.host}:{args.port}/extract-cookies")
    print(f"Writing cookies to {os.path.abspath(args.out_path)}")
    httpd.serve_forever()


if __name__ == "__main__":
    main()
