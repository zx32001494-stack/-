#!/usr/bin/env python3
"""一键启动纸面引擎和看板。默认只听 127.0.0.1，不向 OKX 发私有单。"""

from __future__ import annotations

import argparse
import os
import threading
import webbrowser

from engine.runtime import Engine
from engine.server import serve
from engine.store import ensure_account_base, load_state, save_state


def main() -> None:
    parser = argparse.ArgumentParser(description="OKX 纸面看板")
    parser.add_argument("--reset", action="store_true", help="把总账户清成 40 U，四个旧通道清成各自本金（默认各 10 U），保留学习权重")
    args = parser.parse_args()
    if args.reset:
        state = load_state()
        state.pop("accountBase", None)
        ensure_account_base(state)
        save_state(state)
        print("账本已重置：总账户 40 U，四个旧通道各 10 U。学习权重还在。")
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
