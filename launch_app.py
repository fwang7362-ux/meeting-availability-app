from __future__ import annotations

import os
import threading
import webbrowser

from app import APP_HOST, APP_PID_PATH, APP_PORT, app, init_db, normalize_participant_state


def open_browser() -> None:
    webbrowser.open(f"http://{APP_HOST}:{APP_PORT}")


if __name__ == "__main__":
    APP_PID_PATH.write_text(str(os.getpid()), encoding="ascii")
    init_db()
    normalize_participant_state()
    threading.Timer(1.0, open_browser).start()
    try:
        app.run(host=APP_HOST, port=APP_PORT, debug=False, use_reloader=False)
    finally:
        if APP_PID_PATH.exists():
            APP_PID_PATH.unlink()
