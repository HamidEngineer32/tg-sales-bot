"""Settings, read from environment variables (systemd loads them from the .env file)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from .monitor import parse_target
from .tron import is_tron_address


# A wallet top-up, in Toman: the least and the most a customer can add at once
WALLET_MIN = 10_000
WALLET_MAX = 100_000_000


class ConfigError(Exception):
    pass


def _bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _ints(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in value.replace(" ", "").split(",") if part)


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_ids: frozenset[int]
    panel_url: str
    panel_token: str
    panel_verify_tls: bool
    inbound_ids: tuple[int, ...]
    sub_url_prefix: str
    brand: str
    card_number: str
    card_holder: str
    support: str
    channel: str
    channel_link: str
    trial_enabled: bool
    trial_gb: float
    trial_days: int
    referral_percent: int
    client_prefix: str
    db_path: str
    reminder_hours: int
    backup_hours: int
    # Personal renewal discount offered in expiry reminders (percent, 0 = off) and how many days it lasts
    renew_discount: int = 0
    renew_discount_days: int = 7
    # Devices (simultaneous IPs) per subscription, enforced by 3x-ui's IP limit with Fail2ban. 0 = no limit.
    ip_limit: int = 0
    # Staff who check receipts and give subscriptions by hand, without the other admin powers
    reviewer_ids: frozenset[int] = frozenset()
    # Mini App (the customer page behind the bot's "Open" button). Off while webapp_port is 0.
    webapp_url: str = ""  # public https address of the page, used for the bot's menu button
    webapp_port: int = 0  # port of the built-in web server
    webapp_host: str = "0.0.0.0"
    webapp_cert: str = ""  # TLS certificate and key; both empty = plain HTTP (behind a tunnel or proxy)
    webapp_key: str = ""
    # USDT (TRC20) payments, matched on the chain by their exact amount. Off while usdt_wallet is empty.
    usdt_wallet: str = ""  # the shop's TRON address customers pay to (public address only)
    trongrid_api_key: str = ""  # optional TronGrid key, for higher request limits
    # Check every this many minutes whether the servers can be reached from Iran (check-host.net). 0 = off.
    monitor_minutes: int = 10
    monitor_targets: tuple[str, ...] = ()  # host:port to check instead of the servers in the subscription
    # Health reports from an Iranian relay server (tools/relay_check.py), sent to the Mini App web server.
    # Off while relay_secret is empty; staff hear when reports stop for relay_stale_minutes.
    relay_secret: str = ""
    relay_stale_minutes: int = 30
    # The relay's traffic allowance (/traffic): True if its provider bills traffic in and out added together,
    # False if it bills one direction.
    relay_traffic_both: bool = False
    # Remind a customer once of an order left unfinished for this many minutes (a plan chosen or the card
    # number shown, and no receipt). 0 = off.
    order_reminder_minutes: int = 60
    # The wallet: customers top it up (card or USDT) and pay for subscriptions from it at once.
    wallet_enabled: bool = True
    wallet_topups: tuple[int, ...] = (100_000, 200_000, 500_000, 1_000_000)  # the amounts offered, in Toman
    # Resellers (added with /addreseller): deleting a subscription of theirs gives back the unused part
    # of what they last paid for it. False: nothing is given back.
    reseller_refund: bool = True
    # Show users a "become a reseller" button; their requests come to the admins to approve or reject.
    reseller_signup: bool = True

    def is_admin(self, tg_id: int) -> bool:
        return tg_id in self.admin_ids

    def is_staff(self, tg_id: int) -> bool:
        """Admins and reviewers: both get receipts and can give subscriptions by hand."""
        return tg_id in self.admin_ids or tg_id in self.reviewer_ids


def load_config(env: Mapping[str, str] | None = None) -> Config:
    env = os.environ if env is None else env

    def get(name: str, default: str | None = None) -> str:
        value = env.get(name, default)
        if value is None or value.strip() == "":
            if default is None:
                raise ConfigError(f"{name} is not set in .env")
            return default
        return value.strip()

    panel_url = get("PANEL_URL")
    if not panel_url.endswith("/"):
        panel_url += "/"
    sub_prefix = get("SUB_URL_PREFIX")
    if not sub_prefix.endswith("/"):
        sub_prefix += "/"

    channel = get("CHANNEL", "")
    channel_link = get("CHANNEL_LINK", "")
    if channel.startswith("@") and not channel_link:
        channel_link = f"https://t.me/{channel[1:]}"

    webapp_url = get("WEBAPP_URL", "")
    if webapp_url and not webapp_url.startswith("https://"):
        raise ConfigError("WEBAPP_URL must start with https:// (Telegram opens Mini Apps only over HTTPS)")
    if webapp_url and urlsplit(webapp_url).path == "":
        webapp_url += "/"
    webapp_cert = get("WEBAPP_CERT", "")
    webapp_key = get("WEBAPP_KEY", "")
    if bool(webapp_cert) != bool(webapp_key):
        raise ConfigError("set both WEBAPP_CERT and WEBAPP_KEY, or neither")

    usdt_wallet = get("USDT_WALLET", "")
    if usdt_wallet and not is_tron_address(usdt_wallet):
        raise ConfigError("USDT_WALLET is not a valid TRON (TRC20) address; copy it again from your wallet")

    targets = tuple(t.strip() for t in get("MONITOR_TARGETS", "").split(",") if t.strip())
    for target in targets:
        try:
            parse_target(target)
        except ValueError as exc:
            raise ConfigError(f"MONITOR_TARGETS: {exc} (write host:port, separated by commas)") from exc

    try:
        if not 0 <= int(get("IP_LIMIT", "0")) <= 100:
            raise ConfigError("IP_LIMIT must be between 0 (no limit) and 100")
        if not 0 <= int(get("RENEW_DISCOUNT", "0")) <= 100:
            raise ConfigError("RENEW_DISCOUNT must be a percent between 0 (off) and 100")
        if not 1 <= int(get("RENEW_DISCOUNT_DAYS", "7")) <= 365:
            raise ConfigError("RENEW_DISCOUNT_DAYS must be between 1 and 365")
        webapp_port = int(get("WEBAPP_PORT", "0"))
        monitor_minutes = int(get("MONITOR_MINUTES", "10"))
        if monitor_minutes != 0 and not 5 <= monitor_minutes <= 1440:
            raise ConfigError("MONITOR_MINUTES must be between 5 and 1440 (0 = off)")
        relay_stale_minutes = int(get("RELAY_STALE_MINUTES", "30"))
        if not 15 <= relay_stale_minutes <= 1440:
            raise ConfigError("RELAY_STALE_MINUTES must be between 15 and 1440")
        order_reminder_minutes = int(get("ORDER_REMINDER_MINUTES", "60"))
        if order_reminder_minutes != 0 and not 15 <= order_reminder_minutes <= 720:
            raise ConfigError("ORDER_REMINDER_MINUTES must be between 15 and 720 (0 = off)")
        wallet_topups = tuple(
            int(amount) for amount in get("WALLET_TOPUPS", "100000,200000,500000,1000000").replace(" ", "").split(",") if amount
        )
        if not 1 <= len(wallet_topups) <= 6 or not all(WALLET_MIN <= amount <= WALLET_MAX for amount in wallet_topups):
            raise ConfigError(f"WALLET_TOPUPS must be 1 to 6 amounts in Toman, each from {WALLET_MIN} to {WALLET_MAX}")
    except ValueError as exc:
        raise ConfigError(f"invalid number in .env: {exc}") from exc
    if not 0 <= webapp_port <= 65535:
        raise ConfigError("WEBAPP_PORT must be between 1 and 65535 (0 = Mini App off)")
    if webapp_url and not webapp_port:
        raise ConfigError("WEBAPP_URL is set but WEBAPP_PORT is not: the Mini App needs its web server")
    relay_secret = get("RELAY_SECRET", "")
    if relay_secret and len(relay_secret) < 16:
        raise ConfigError("RELAY_SECRET must be at least 16 characters (bash install.sh relay makes one)")
    if relay_secret and not webapp_url:
        raise ConfigError("RELAY_SECRET is set but the Mini App web server is not (WEBAPP_URL): the relay reports to it")
    relay_traffic_count = get("RELAY_TRAFFIC_COUNT", "one").lower()
    if relay_traffic_count not in ("one", "both"):
        raise ConfigError("RELAY_TRAFFIC_COUNT must be one (the provider bills one direction) or both")

    try:
        return Config(
            bot_token=get("BOT_TOKEN"),
            admin_ids=frozenset(_ints(get("ADMIN_IDS"))),
            panel_url=panel_url,
            panel_token=get("PANEL_TOKEN"),
            panel_verify_tls=_bool(get("PANEL_VERIFY_TLS", "false")),
            inbound_ids=_ints(get("INBOUND_IDS", "")),
            sub_url_prefix=sub_prefix,
            brand=get("BRAND", "VPN"),
            card_number=get("CARD_NUMBER"),
            card_holder=get("CARD_HOLDER", ""),
            support=get("SUPPORT", ""),
            channel=channel,
            channel_link=channel_link,
            trial_enabled=_bool(get("TRIAL_ENABLED", "true")),
            trial_gb=float(get("TRIAL_GB", "1")),
            trial_days=int(get("TRIAL_DAYS", "1")),
            referral_percent=int(get("REFERRAL_PERCENT", "10")),
            client_prefix=get("CLIENT_PREFIX", "tg"),
            db_path=get("DB_PATH", "data/bot.db"),
            reminder_hours=int(get("REMINDER_HOURS", "6")),
            backup_hours=int(get("BACKUP_HOURS", "24")),
            reviewer_ids=frozenset(_ints(get("REVIEWER_IDS", ""))),
            ip_limit=int(get("IP_LIMIT", "0")),
            renew_discount=int(get("RENEW_DISCOUNT", "0")),
            renew_discount_days=int(get("RENEW_DISCOUNT_DAYS", "7")),
            webapp_url=webapp_url,
            webapp_port=webapp_port,
            webapp_host=get("WEBAPP_HOST", "0.0.0.0"),
            webapp_cert=webapp_cert,
            webapp_key=webapp_key,
            usdt_wallet=usdt_wallet,
            trongrid_api_key=get("TRONGRID_API_KEY", ""),
            monitor_minutes=monitor_minutes,
            monitor_targets=targets,
            relay_secret=relay_secret,
            relay_stale_minutes=relay_stale_minutes,
            relay_traffic_both=relay_traffic_count == "both",
            order_reminder_minutes=order_reminder_minutes,
            wallet_enabled=_bool(get("WALLET_ENABLED", "true")),
            wallet_topups=wallet_topups,
            reseller_refund=_bool(get("RESELLER_REFUND", "true")),
            reseller_signup=_bool(get("RESELLER_SIGNUP", "true")),
        )
    except ValueError as exc:
        raise ConfigError(f"invalid number in .env: {exc}") from exc
