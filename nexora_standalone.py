"""Cross-platform standalone launcher for Nexora (source & PyInstaller executables).

Starts the FastAPI/Uvicorn backend in-process on Windows, Linux, or macOS,
prints local and LAN access URLs, and opens Nexora in the default browser.
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import urllib.request
import webbrowser


def _wait_for_server(url: str, timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                if 200 <= resp.status < 500:
                    return True
        except Exception:
            time.sleep(0.2)
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description="Nexora — Xbox 360 Management & Utility Suite")
    parser.add_argument("--host", default=os.environ.get("NEXORA_HOST", "0.0.0.0"), help="Bind host (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("NEXORA_PORT", "8420")), help="Port (default: 8420)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open a browser window automatically")
    parser.add_argument("--sim", action="store_true", help="Start with the built-in Xbox 360 simulator enabled")
    args = parser.parse_args()

    if args.sim:
        os.environ["NEXORA_SIMULATION"] = "1"

    # Import backend AFTER setting env vars so config resolves properly
    import uvicorn
    from backend.core import config
    from backend.main import app

    local_url = f"http://127.0.0.1:{args.port}"
    lan_addrs = config.get_lan_addresses()

    print("=" * 60)
    print(f"  Nexora v{config.APP_VERSION} — Xbox 360 Management & Utility Suite")
    print("=" * 60)
    print(f"  Local URL : {local_url}")
    for ip in lan_addrs:
        print(f"  LAN / PWA : http://{ip}:{args.port}")
    print(f"  Data dir  : {config.DATA_DIR}")
    print("  Press Ctrl+C to stop.")
    print("=" * 60, flush=True)

    if not args.no_browser:
        def _open_when_ready() -> None:
            if _wait_for_server(f"{local_url}/api/health", timeout=25.0):
                try:
                    webbrowser.open(local_url)
                except Exception:
                    pass
        threading.Thread(target=_open_when_ready, daemon=True).start()

    # Use direct app object (required for PyInstaller frozen executables)
    uv_config = uvicorn.Config(
        app,
        host=args.host,
        port=args.port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(uv_config)
    try:
        server.run()
    except KeyboardInterrupt:
        print("\nShutting down Nexora...")


if __name__ == "__main__":
    main()
