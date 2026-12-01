"""python -m server            -> sobe a API + MCP (SERVER_HOST:SERVER_PORT)
python -m server gen-tokens -> imprime dois tokens aleatórios para colar no .env
"""
from __future__ import annotations

import logging
import secrets
import sys


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "gen-tokens":
        print(f"CLIENT_TOKEN={secrets.token_urlsafe(32)}")
        print(f"WORKER_TOKEN={secrets.token_urlsafe(32)}")
        return 0
    import uvicorn

    from .api import create_app
    from .config import load_server_settings

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", datefmt="%H:%M:%S")
    s = load_server_settings()
    uvicorn.run(create_app(s), host=s.host, port=s.port, log_level="warning", proxy_headers=True,
                forwarded_allow_ips="127.0.0.1")
    return 0


if __name__ == "__main__":
    sys.exit(main())
