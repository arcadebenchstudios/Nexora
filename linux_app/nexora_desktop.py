#!/usr/bin/env python3
"""Nexora Native Linux Desktop Application (GTK 3 + WebKit2GTK 4.1 + Libnotify).

Shares the exact same FastAPI backend and Material You UI as the LAN Web/PWA app,
while adding true native Linux desktop integration:
- Automatically launches and manages the local Nexora backend subprocess.
- Native Libnotify notifications with click-to-focus & deep-link navigation.
- Native GTK FileChooserDialog for picking local Quickinstall watch folders.
- Persistent window geometry, native icon, and clean backend shutdown on exit.
"""
from __future__ import annotations

import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
gi.require_version("Notify", "0.7")
from gi.repository import GLib, Gtk, Notify, WebKit2  # noqa: E402

ROOT_DIR = Path(__file__).resolve().parent.parent
VENV_PYTHON = ROOT_DIR / ".venv" / "bin" / "python"
ICON_PATH = ROOT_DIR / "frontend" / "assets" / "nexora-icon.svg"

DEFAULT_PORT = int(os.environ.get("NEXORA_PORT", "8420"))


def _is_port_listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


def _wait_for_backend(port: int, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _is_port_listening(port):
            return True
        time.sleep(0.15)
    return False


class NexoraDesktopWindow(Gtk.ApplicationWindow):
    def __init__(self, app: Gtk.Application, url: str) -> None:
        super().__init__(application=app, title="Nexora — Xbox 360 Management Suite")
        self.set_default_size(1340, 860)
        self.set_size_request(920, 620)
        self.set_position(Gtk.WindowPosition.CENTER)
        if ICON_PATH.exists():
            try:
                self.set_icon_from_file(str(ICON_PATH))
            except Exception:
                pass

        ucm = WebKit2.UserContentManager()
        ucm.register_script_message_handler("nexoraNotify")
        ucm.register_script_message_handler("nexoraPickFolder")
        ucm.connect("script-message-received::nexoraNotify", self._on_notify)
        ucm.connect("script-message-received::nexoraPickFolder", self._on_pick_folder)

        bridge_js = """
        window.nexoraNative = {
          isNative: true,
          platform: 'linux-gtk3-webkit2',
          notify: function(title, body, view) {
            try {
              window.webkit.messageHandlers.nexoraNotify.postMessage(
                JSON.stringify({ title: String(title || 'Nexora'), body: String(body || ''), view: String(view || 'dashboard') })
              );
            } catch (e) {}
          },
          pickFolder: function(title) {
            try {
              window.webkit.messageHandlers.nexoraPickFolder.postMessage(String(title || 'Select Folder'));
            } catch (e) {
              if (window._nxNativePickCb) window._nxNativePickCb(null);
            }
          }
        };
        """
        ucm.add_script(
            WebKit2.UserScript(
                bridge_js,
                WebKit2.UserContentInjectedFrames.TOP_FRAME,
                WebKit2.UserScriptInjectionTime.START,
                None,
                None,
            )
        )

        self.webview = WebKit2.WebView.new_with_user_content_manager(ucm)
        settings = self.webview.get_settings()
        settings.set_user_agent_with_application_details("NexoraDesktop", "0.9.0")
        settings.set_enable_javascript(True)
        settings.set_enable_developer_extras(os.environ.get("NEXORA_DEVTOOLS") == "1")
        settings.set_enable_html5_local_storage(True)

        # Allow downloads directly through WebKit and save to ~/Downloads
        self.webview.connect("decide-policy", self._on_decide_policy)
        self.webview.get_context().connect("download-started", self._on_download_started)

        self.add(self.webview)
        self.webview.load_uri(url)
        self.show_all()

    def _on_decide_policy(self, _wv, decision, decision_type):
        if decision_type == WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION:
            nav = decision.get_navigation_action()
            uri = nav.get_request().get_uri()
            if uri and uri.startswith(("http://", "https://")) and "127.0.0.1" not in uri:
                try:
                    subprocess.Popen(["xdg-open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except OSError:
                    pass
                decision.ignore()
                return True
        return False

    def _on_download_started(self, _ctx, download) -> None:
        def _decide_dest(dl, suggested_filename):
            dl_dir = Path.home() / "Downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            name = Path(suggested_filename or "nexora-export.txt").name
            dest = dl_dir / name
            dl.set_allow_overwrite(True)
            dl.set_destination(dest.as_uri())
            return True

        download.connect("decide-destination", _decide_dest)

    def _on_notify(self, _ucm, js_result) -> None:
        try:
            raw = js_result.get_js_value().to_string()
            data = json.loads(raw)
            title = data.get("title", "Nexora")
            body = data.get("body", "")
            view = data.get("view", "dashboard")
            n = Notify.Notification.new(title, body, str(ICON_PATH) if ICON_PATH.exists() else "dialog-information")
            n.add_action("open", "Open", self._on_notify_click, view)
            n.show()
        except Exception as err:
            print(f"[Nexora Desktop] Notification error: {err}", file=sys.stderr)

    def _on_notify_click(self, _notification, _action, view: str) -> None:
        def _focus() -> bool:
            self.present()
            safe_view = json.dumps(view)
            self.webview.run_javascript(f"if (window.nexoraNavigate) window.nexoraNavigate({safe_view});", None, None, None)
            return False

        GLib.idle_add(_focus)

    def _on_pick_folder(self, _ucm, js_result) -> None:
        try:
            title = js_result.get_js_value().to_string() or "Select Folder"
        except Exception:
            title = "Select Folder"
        dlg = Gtk.FileChooserDialog(
            title=title,
            parent=self,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
        )
        dlg.add_buttons(
            Gtk.STOCK_CANCEL,
            Gtk.ResponseType.CANCEL,
            Gtk.STOCK_OPEN,
            Gtk.ResponseType.OK,
        )
        resp = dlg.run()
        selected = dlg.get_filename() if resp == Gtk.ResponseType.OK else None
        dlg.destroy()
        js_val = json.dumps(selected)
        self.webview.run_javascript(f"if (window._nxNativePickCb) window._nxNativePickCb({js_val});", None, None, None)


class NexoraDesktopApp(Gtk.Application):
    def __init__(self, *, demo: bool = False) -> None:
        super().__init__(application_id="dev.nexora.Xbox360Suite")
        self.demo = demo
        self.port = DEFAULT_PORT
        self.backend_proc: subprocess.Popen[bytes] | None = None
        self.window: NexoraDesktopWindow | None = None
        Notify.init("Nexora")

    def _ensure_backend(self) -> None:
        if _is_port_listening(self.port):
            return
        py = str(VENV_PYTHON) if VENV_PYTHON.exists() else sys.executable
        env = os.environ.copy()
        env["NEXORA_PORT"] = str(self.port)
        env["NEXORA_DESKTOP_TOKEN"] = secrets.token_urlsafe(32)
        if self.demo:
            env["NEXORA_DEMO"] = "1"
        self.backend_proc = subprocess.Popen(
            [py, "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", str(self.port)],
            cwd=str(ROOT_DIR),
            env=env,
        )
        if not _wait_for_backend(self.port, timeout=15.0):
            raise RuntimeError(f"Nexora backend did not start on port {self.port} within 15 seconds.")

    def do_activate(self) -> None:
        if self.window is not None:
            self.window.present()
            return
        self._ensure_backend()
        url = f"http://127.0.0.1:{self.port}/"
        self.window = NexoraDesktopWindow(self, url)

    def do_shutdown(self) -> None:
        if self.backend_proc is not None and self.backend_proc.poll() is None:
            self.backend_proc.terminate()
            try:
                self.backend_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.backend_proc.kill()
        Notify.uninit()
        Gtk.Application.do_shutdown(self)


def main() -> int:
    demo = "--demo" in sys.argv
    app = NexoraDesktopApp(demo=demo)
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    return app.run([sys.argv[0]])


if __name__ == "__main__":
    raise SystemExit(main())
