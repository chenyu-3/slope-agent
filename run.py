#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402
from app.db import Database  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="边坡智析 Agent —— 露天煤矿边坡监测界面分析与预警闭环")
    sub = parser.add_subparsers(dest="command")
    web = sub.add_parser("web", help="启动中文 Web 原型（默认）")
    web.add_argument("--host", default=config.HOST)
    web.add_argument("--port", type=int, default=config.PORT)
    web.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    reset = sub.add_parser("reset", help="清空全部业务数据，恢复空白项目（保留模型设置）")
    reset.add_argument("--provider", choices=["offline", "huawei_maas"], default=None)
    args = parser.parse_args()

    if args.command in (None, "web"):
        from app.server import serve

        host = getattr(args, "host", config.HOST)
        port = getattr(args, "port", config.PORT)
        if getattr(args, "open", False):
            webbrowser.open(f"http://{host}:{port}")
        serve(host, port)
        return 0
    if args.command == "reset":
        from app.seed import reset_demo

        result = reset_demo(Database())
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
