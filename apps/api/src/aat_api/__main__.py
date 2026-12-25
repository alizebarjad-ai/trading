"""Run the API with: python -m aat_api (binds to 127.0.0.1 only unless --host is given).

AAT_ENV and DATABASE_URL must be set in the environment (see .env.example).
"""

from __future__ import annotations

import argparse

import uvicorn

from aat_api.main import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="AAT Command Center API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    uvicorn.run(create_app(), host=args.host, port=args.port, reload=False)


if __name__ == "__main__":
    main()
