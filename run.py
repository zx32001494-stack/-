#!/usr/bin/env python3
"""一键启动纸面引擎和看板。默认只听 127.0.0.1，不向 OKX 发私有单。"""

from __future__ import annotations

import os
import threading
import webbrowser

from engine.runtime import Engine
from engine.server import serve


def main() -> None:
    port = int(os.environ.get("PORT", "8787"))
    host = os.environ.get("HOST", "127.0.0.1")
    engine = Engine()
    engine.start()
    url = f"http://{host}:{port}/"
    if os.environ.get("OPEN_BROWSER", "1") != "0":
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    serve(engine, host, port)


if __name__ == "__main__":
    main()
