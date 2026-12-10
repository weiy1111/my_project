from __future__ import annotations

import argparse

from web.dashboard import serve


def main() -> None:
    parser = argparse.ArgumentParser(description="启动本地 A 股推送 dashboard")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", default="data/monitor.db")
    args = parser.parse_args()
    serve(args.host, args.port, args.db)


if __name__ == "__main__":
    main()
