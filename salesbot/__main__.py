"""Entry point: python -m salesbot"""

from __future__ import annotations

import logging
import sys

from telegram import Update

from .bot import SalesBot
from .config import ConfigError, load_config
from .db import DB
from .logic import Shop
from .panel import Panel


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # httpx logs every request URL at INFO, and Telegram URLs contain the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        sys.exit(2)
    db = DB(cfg.db_path)
    panel = Panel(cfg.panel_url, cfg.panel_token, cfg.panel_verify_tls)
    shop = Shop(cfg, db, panel)
    app = SalesBot(cfg, db, shop, panel).build()
    app.run_polling(allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY])


if __name__ == "__main__":
    main()
