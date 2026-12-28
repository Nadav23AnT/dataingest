"""Entry point: local server + desktop window.  python -m app.main [--browser]"""
import multiprocessing
import secrets
import socket
import sys
import threading
import time
import webbrowser

import uvicorn

from .server import create_app


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    multiprocessing.freeze_support()     # in the single-file build, document readers start as copies of this program
    if "--selftest" in sys.argv:
        from .selftest import run
        sys.exit(run())
    port, token = free_port(), secrets.token_urlsafe(24)
    app = create_app(token)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", log_config=None))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    url = f"http://127.0.0.1:{port}/"

    def in_browser():
        print(f"DataIngest is running at {url}  (Ctrl+C to stop)")
        webbrowser.open(url)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass

    if "--browser" in sys.argv:
        return in_browser()
    try:
        import webview
        app.state.window = webview.create_window("DataIngest (NadavChen)", url, width=1360, height=900, min_size=(900, 640))
        webview.start()
    except Exception as ex:      # no GUI toolkit (common on a Linux server): same app, in the browser
        app.state.window = None
        print(f"No desktop window available ({ex}).")
        in_browser()


if __name__ == "__main__":
    main()
