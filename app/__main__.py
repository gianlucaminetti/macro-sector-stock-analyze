import argparse

import uvicorn

from app.config import get_settings


def main() -> None:
    parser = argparse.ArgumentParser(description="Macro Sector & Stock Analyzer")
    defaults = get_settings()
    parser.add_argument("--host", default=defaults.app_host)
    parser.add_argument("--port", type=int, default=18106)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    settings = get_settings()
    settings.app_host = args.host
    settings.app_port = args.port
    uvicorn.run("app.main:app", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
