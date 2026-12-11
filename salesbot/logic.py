"""Business rules: discounts, creating and renewing panel clients, trials, referral rewards, reminders,
and the amounts of USDT payments."""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import time
from dataclasses import dataclass

from .config import Config
from .db import DB
from .panel import Panel, PanelError
from .tron import CENT, usdt_for_toman
from .utils import DAY_MS, GB, now_ms, random_code, random_id

log = logging.getLogger(__name__)

REFERRAL_CODE_DAYS = 60
RENEWAL_CODE_PREFIX = "T"  # referral rewards start with R, so the two never mix
WELCOME_CODE_PREFIX = "W"  # first-purchase codes, offered when a free trial ends

# The follow-up of a free trial: a first-purchase discount set by the admins with /trialoffer (0 = off).
# It goes out a little before the trial is over, while the customer can still reach Telegram through it.
TRIAL_OFFER_KEY = "trial_offer"  # settings key: {"percent": 20, "hours": 24}
TRIAL_OFFER_HOURS = 24  # how long the code is good for, unless set otherwise
TRIAL_ENDING_HOURS = 3  # "ending": this long before its time is up,
TRIAL_ENDING_LEFT = 0.2  # or with this share of its traffic left

# USDT payments: the customer has USDT_MINUTES to pay the order's amount. A payment that arrives later,
# up to USDT_WATCH_HOURS after the amount was given, is still matched to the order, so the amount stays
# reserved for that long. Amounts of open orders differ by at least a cent.
USDT_RATE_KEY = "usdt_rate"  # settings key: Toman per USDT, set by the admins with /usdtrate
USDT_MINUTES = 60
USDT_WATCH_HOURS = 24
USDT_SLOTS = 100  # how many cents above the price an amount may go to stay unique


class ShopError(Exception):
    """An error with a message that is safe to show to the user."""


@dataclass
class ServiceStatus:
    total: int  # bytes, 0 = unlimited
    used: int
    remaining: int | None
    expiry: int  # ms: >0 absolute, <0 starts after first use (duration), 0 = never
    enabled: bool
    active: bool
    days_left: int | None
    delayed_days: int | None


@dataclass
class Fulfilment:
    service: sqlite3.Row | None  # None for a wallet top-up
    created: bool
    referral: tuple[int, str] | None  # (referrer tg id, reward code)
    balance: int | None = None  # the wallet after a top-up


def apply_discount(price: int, percent: int) -> int:
    percent = max(0, min(100, percent))
    return max(0, price - price * percent // 100)


def renewed_expiry(current: int, days: int, now: int) -> int:
    """New expiry after adding `days`.

    current < 0: not started yet (starts on first use) -> lengthen the delayed period.
    current == 0 or already expired: start from now.
    otherwise: extend from the current expiry.
    """
    add = days * DAY_MS
    if current < 0:
        return current - add
    if current == 0 or current <= now:
        return now + add
    return current + add


def refund_share(status: "ServiceStatus", days: int, paid: int, now: int) -> int:
    """The unused part of `paid` for a subscription bought for `days`: by time or by traffic left, whichever
    is less, rounded down to a thousand Toman. Nothing for one that is over; one paused by the reseller is
    not over. `now` in milliseconds."""
    expired = 0 < status.expiry <= now
    depleted = status.total > 0 and status.used >= status.total
    if expired or depleted or paid <= 0:
        return 0
    shares = []
    if status.expiry > 0 and days > 0:
        shares.append(min(1.0, max(0.0, (status.expiry - now) / (days * DAY_MS))))
    if status.total > 0:
        shares.append(min(1.0, (status.remaining or 0) / status.total))
    share = min(shares) if shares else 1.0  # not started yet and unlimited: all of it
    return int(paid * share) // 1000 * 1000


def compute_status(traffic: dict, now: int) -> ServiceStatus:
    used = int(traffic.get("up") or 0) + int(traffic.get("down") or 0)
    total = int(traffic.get("total") or 0)
    expiry = int(traffic.get("expiryTime") or 0)
    enabled = bool(traffic.get("enable", True))
    remaining = max(total - used, 0) if total > 0 else None
    days_left = math.ceil((expiry - now) / DAY_MS) if expiry > 0 else None
    if days_left is not None:
        days_left = max(days_left, 0)
    delayed_days = round(-expiry / DAY_MS) if expiry < 0 else None
    expired = expiry > 0 and expiry <= now
    depleted = total > 0 and used >= total
    return ServiceStatus(
        total=total,
        used=used,
        remaining=remaining,
        expiry=expiry,
        enabled=enabled,
        active=enabled and not expired and not depleted,
        days_left=days_left,
        delayed_days=delayed_days,
    )


def trial_followup_reason(status: ServiceStatus, now: int) -> str | None:
    """'ended' or 'ending' when it is time to follow a trial up, else None. `now` in milliseconds."""
    if not status.active:
        return "ended"
    if status.expiry > 0 and status.expiry - now <= TRIAL_ENDING_HOURS * 3_600_000:
        return "ending"
    if status.total > 0 and (status.remaining or 0) <= status.total * TRIAL_ENDING_LEFT:
        return "ending"
    return None


def reminder_reason(status: ServiceStatus, reminded_at: int, now_s: int) -> str | None:
    """Why the user should be reminded to renew, or None. Limits how often reminders repeat."""
    since = now_s - reminded_at
    if not status.active:
        return "ended" if since > 7 * 86400 else None
    if since < 86400:
        return None
    if status.days_left is not None and status.days_left <= 3:
        return "days"
    if status.remaining is not None and status.total > 0 and status.remaining <= max(GB, status.total // 10):
        return "traffic"
    return None


class Shop:
    def __init__(self, cfg: Config, db: DB, panel: Panel):
        self.cfg = cfg
        self.db = db
        self.panel = panel

    def sub_link(self, service: sqlite3.Row) -> str:
        return self.cfg.sub_url_prefix + service["sub_id"]

    # ---- discounts ---------------------------------------------------------
    def check_code(self, code: str, tg_id: int) -> int:
        """Return the discount percent for `code`, or raise ShopError with the reason."""
        row = self.db.get_code(code.strip())
        if row is None or not row["active"]:
            raise ShopError("این کد تخفیف وجود نداره.")
        if row["owner_id"] is not None and row["owner_id"] != tg_id:
            raise ShopError("این کد تخفیف مال یه کاربر دیگه‌ست.")
        if row["expires_at"] is not None and row["expires_at"] < time.time():
            raise ShopError("مهلت استفاده از این کد تموم شده.")
        if row["max_uses"] and row["used"] >= row["max_uses"]:
            raise ShopError("ظرفیت استفاده از این کد پر شده.")
        if self.db.code_used_by(row["code"], tg_id):
            raise ShopError("قبلاً از این کد استفاده کردی.")
        return int(row["percent"])

    # ---- panel operations --------------------------------------------------
    def _require_inbounds(self) -> None:
        if not self.cfg.inbound_ids:
            raise ShopError("ربات هنوز کامل تنظیم نشده (INBOUND_IDS خالیه). لطفاً به پشتیبانی خبر بده.")

    async def create_service(
        self,
        tg_id: int,
        gb: float,
        days: int,
        plan_id: int | None,
        label: str,
        trial: bool = False,
        comment: str | None = None,
        reseller_id: int | None = None,
        customer: str | None = None,
    ) -> sqlite3.Row:
        self._require_inbounds()
        email = f"{self.cfg.client_prefix}{tg_id}_{label}"
        sub_id = random_id(16)
        expiry = now_ms() + days * DAY_MS if trial else -days * DAY_MS
        client = {
            "email": email,
            "subId": sub_id,
            "enable": True,
            "totalGB": int(gb * GB),
            "expiryTime": expiry,
            "limitIp": self.cfg.ip_limit,
            "tgId": tg_id,
            "comment": comment or ("trial" if trial else f"order {label}"),
        }
        await self.panel.add_client(client, self.cfg.inbound_ids)
        service_id = self.db.add_service(
            tg_id, email, sub_id, plan_id, is_trial=trial, reseller_id=reseller_id, customer=customer
        )
        return self.db.get_service(service_id)

    async def renew_service(
        self, service: sqlite3.Row, plan: sqlite3.Row, gb: float | None = None, days: int | None = None
    ) -> None:
        """Refill and extend a subscription. gb and days default to the plan's (orders pass what they promised)."""
        email = service["email"]
        gb = float(plan["gb"]) if gb is None else gb
        days = int(plan["days"]) if days is None else days
        client = await self.panel.get_client(email)
        changes = {
            "expiryTime": renewed_expiry(int(client.get("expiryTime") or 0), days, now_ms()),
            "totalGB": int(gb * GB),
            "enable": True,
        }
        if self.cfg.ip_limit > 0 and not int(client.get("limitIp") or 0):
            changes["limitIp"] = self.cfg.ip_limit  # a limit set by hand in the panel is kept
        await self.panel.reset_traffic(email)
        await self.panel.update_client(email, changes, client)
        self.db.set_service_plan(service["id"], plan["id"])

    async def give(self, tg_id: int, gb: float, days: int, plan_id: int | None, staff_id: int) -> sqlite3.Row:
        """A subscription made by hand (a cash payment, a gift), kept as a free order for the record."""
        order_id = self.db.create_order(tg_id, plan_id or 0, "manual", 0, gb=gb, days=days)
        try:
            service = await self.create_service(
                tg_id, gb, days, plan_id, label=str(order_id), comment=f"manual {order_id} by {staff_id}"
            )
        except Exception:
            self.db.finish_order(order_id, "cancelled", staff_id)
            raise
        self.db.finish_order(order_id, "approved", staff_id, service["id"])
        return service

    async def renew_by_hand(self, service: sqlite3.Row, plan: sqlite3.Row, staff_id: int) -> None:
        """Renew without payment in the bot, kept as a free order for the record."""
        order_id = self.db.create_order(
            service["tg_id"], plan["id"], "manual_renew", 0, service["id"], gb=float(plan["gb"]), days=int(plan["days"])
        )
        try:
            await self.renew_service(service, plan)
        except Exception:
            self.db.finish_order(order_id, "cancelled", staff_id)
            raise
        self.db.finish_order(order_id, "approved", staff_id, service["id"])

    # ---- resellers ---------------------------------------------------------
    # A reseller pays from their wallet at the plan's reseller price; the subscription is made in their name
    # (tg_id) and marked as theirs (reseller_id), with the name they gave their customer. If the panel
    # fails, the order is rejected and the money goes straight back into the wallet.
    async def resell(self, reseller_id: int, plan: sqlite3.Row, customer: str) -> sqlite3.Row:
        if plan["reseller_price"] is None or not plan["active"]:
            raise ShopError("این پلن برای نماینده‌ها فروشی نیست.")
        self._require_inbounds()
        order_id = self.db.start_resale(reseller_id, plan, "resell")
        if order_id is None:
            raise ShopError("موجودی کیف پولت برای این پلن کافی نیست.")
        try:
            service = await self.create_service(
                reseller_id,
                float(plan["gb"]),
                int(plan["days"]),
                plan["id"],
                label=str(order_id),
                comment=f"reseller {reseller_id}: {customer}",
                reseller_id=reseller_id,
                customer=customer,
            )
        except Exception:
            self._undo_resale(order_id)
            raise
        self.db.finish_order(order_id, "approved", None, service["id"])
        return service

    async def resell_renew(self, reseller_id: int, service: sqlite3.Row, plan: sqlite3.Row) -> None:
        if service["reseller_id"] != reseller_id or not service["active"]:
            raise ShopError("این اشتراک مال تو نیست.")
        if plan["reseller_price"] is None or not plan["active"]:
            raise ShopError("این پلن برای نماینده‌ها فروشی نیست.")
        order_id = self.db.start_resale(reseller_id, plan, "resell_renew", service["id"])
        if order_id is None:
            raise ShopError("موجودی کیف پولت برای این پلن کافی نیست.")
        try:
            await self.renew_service(service, plan)
        except Exception:
            self._undo_resale(order_id)
            raise
        self.db.finish_order(order_id, "approved", None, service["id"])

    def _undo_resale(self, order_id: int) -> None:
        self.db.finish_order(order_id, "rejected", None)
        if self.db.refund_to_balance(order_id, None) is None:
            log.error("reseller order %s failed and its payment could not be given back", order_id)

    async def resale_refund(self, service: sqlite3.Row) -> int:
        """What deleting a reseller's subscription gives back: the share of what they last paid for it that
        is still unused, by time or by traffic, whichever is less, rounded down to a thousand Toman."""
        if not self.cfg.reseller_refund:
            return 0
        last = self.db.last_resale(service["id"])
        if last is None or int(last["final_price"]) <= 0:
            return 0
        try:
            status = await self.status(service)
        except PanelError as exc:
            if "not found" in str(exc).lower():  # deleted in the panel by hand: nothing left to give back
                return 0
            raise
        return refund_share(status, int(last["days"] or 0), int(last["final_price"]), now_ms())

    async def delete_resale(self, reseller_id: int, service: sqlite3.Row) -> tuple[int, int]:
        """Delete a reseller's subscription from the panel and give back its unused part.
        Returns (amount given back, wallet after it)."""
        if service["reseller_id"] != reseller_id or not service["active"]:
            raise ShopError("این اشتراک مال تو نیست.")
        refund = await self.resale_refund(service)
        try:
            await self.panel.delete_client(service["email"])
        except PanelError as exc:
            if "not found" not in str(exc).lower():  # already deleted in the panel by hand
                raise
        balance = self.db.close_resale(service["id"], reseller_id, refund)
        if balance is None:
            raise ShopError("این اشتراک قبلاً حذف شده.")
        return refund, balance

    async def set_enabled(self, service: sqlite3.Row, enabled: bool) -> None:
        """Pause a subscription or start it again, keeping its traffic and expiry."""
        await self.panel.update_client(service["email"], {"enable": enabled})

    async def apply_ip_limit(self) -> tuple[int, int, int]:
        """Give every subscription without a device limit the configured one.

        Returns (changed, already limited, failed). Limits set by hand in the panel are kept."""
        changed = kept = failed = 0
        for service in self.db.active_services():
            try:
                client = await self.panel.get_client(service["email"])
                if int(client.get("limitIp") or 0) > 0:
                    kept += 1
                    continue
                await self.panel.update_client(service["email"], {"limitIp": self.cfg.ip_limit}, client)
                changed += 1
            except PanelError as exc:
                log.warning("device limit for %s failed: %s", service["email"], exc)
                failed += 1
        return changed, kept, failed

    async def clear_ip_limit(self) -> tuple[int, int, int]:
        """Take the device limit off every subscription. Returns (changed, had none, failed)."""
        changed = free = failed = 0
        for service in self.db.active_services():
            try:
                client = await self.panel.get_client(service["email"])
                if int(client.get("limitIp") or 0) <= 0:
                    free += 1
                    continue
                await self.panel.update_client(service["email"], {"limitIp": 0}, client)
                changed += 1
            except PanelError as exc:
                log.warning("removing the device limit of %s failed: %s", service["email"], exc)
                failed += 1
        return changed, free, failed

    async def status(self, service: sqlite3.Row) -> ServiceStatus:
        return compute_status(await self.panel.traffic(service["email"]), now_ms())

    async def create_trial(self, tg_id: int) -> sqlite3.Row:
        if not self.db.take_trial(tg_id):
            raise ShopError("قبلاً اکانت تست گرفتی. برای ادامه یکی از پلن‌ها رو بخر.")
        try:
            return await self.create_service(
                tg_id, self.cfg.trial_gb, self.cfg.trial_days, None, label="trial", trial=True
            )
        except Exception:
            self.db.release_trial(tg_id)
            raise

    # ---- USDT payments -----------------------------------------------------
    def usdt_rate(self) -> int:
        """Toman per USDT set with /usdtrate; 0 = not set."""
        row = self.db.get_setting(USDT_RATE_KEY)
        return int(row["value"]) if row is not None else 0

    def usdt_ready(self) -> bool:
        return bool(self.cfg.usdt_wallet) and self.usdt_rate() > 0

    @staticmethod
    def usdt_deadline(order: sqlite3.Row) -> int:
        return int(order["usdt_at"] or 0) + USDT_MINUTES * 60

    def usdt_quote_open(self, order: sqlite3.Row) -> bool:
        """The order already has a USDT amount and the customer still has time to pay it."""
        return order["usdt_amount"] is not None and order["usdt_tx"] is None and self.usdt_deadline(order) > time.time()

    def quote_usdt(self, order: sqlite3.Row) -> int | None:
        """Give the order a USDT amount (micro-USDT) that no other unpaid order has, so the payment can be
        recognised on the chain by its amount alone. None if the order can't take one now."""
        rate = self.usdt_rate()
        if rate <= 0 or int(order["final_price"]) <= 0:
            return None
        base = usdt_for_toman(int(order["final_price"]), rate)
        taken = self.db.reserved_usdt_amounts(int(time.time()) - USDT_WATCH_HOURS * 3600, except_order=order["id"])
        for step in range(USDT_SLOTS):
            amount = base + step * CENT
            if amount not in taken:
                return amount if self.db.set_usdt_quote(order["id"], amount) else None
        log.error("no free USDT amount for order %s near %s", order["id"], base)
        return None

    # ---- orders ------------------------------------------------------------
    async def fulfil(self, order_id: int, admin_id: int | None) -> Fulfilment:
        """Deliver an order that is in 'processing'. On failure the order goes back to 'pending'."""
        order = self.db.get_order(order_id)
        if order["kind"] == "topup":
            balance = self.db.credit_topup(order_id, admin_id)
            if balance is None:
                self.db.move_order(order_id, "pending", ("processing",))
                raise ShopError("کیف پول این مشتری شارژ نشد.")
            return Fulfilment(service=None, created=False, referral=None, balance=balance)
        plan = self.db.get_plan(order["plan_id"])
        if plan is None:
            self.db.move_order(order_id, "pending", ("processing",))
            raise ShopError("پلن این سفارش پیدا نشد.")
        # What the customer saw when ordering, even if the admin has edited the plan since.
        gb = float(order["gb"] if order["gb"] is not None else plan["gb"])
        days = int(order["days"] if order["days"] is not None else plan["days"])
        try:
            if order["kind"] == "renew":
                service = self.db.get_service(order["service_id"])
                if service is None:
                    raise ShopError("اشتراکی که قرار بود تمدید بشه پیدا نشد.")
                await self.renew_service(service, plan, gb, days)
                created = False
            else:
                service = await self.create_service(order["tg_id"], gb, days, plan["id"], label=str(order_id))
                created = True
        except (PanelError, ShopError):
            self.db.move_order(order_id, "pending", ("processing",))
            raise
        self.db.finish_order(order_id, "approved", admin_id, service["id"])
        if order["discount_code"]:
            self.db.record_code_use(order["discount_code"], order["tg_id"], order_id)
        referral = self.reward_referrer(order["tg_id"]) if order["final_price"] > 0 else None
        return Fulfilment(service=self.db.get_service(service["id"]), created=created, referral=referral)

    def renewal_offer(self, tg_id: int) -> sqlite3.Row | None:
        """The user's personal one-time renewal discount (RENEW_DISCOUNT), reusing one still valid."""
        if self.cfg.renew_discount <= 0:
            return None
        existing = self.db.renewal_code(tg_id)
        if existing is not None:
            return existing
        expires = int(time.time()) + self.cfg.renew_discount_days * 86400
        for _ in range(5):
            code = random_code(RENEWAL_CODE_PREFIX, 7)
            if self.db.add_code(code, self.cfg.renew_discount, max_uses=1, expires_at=expires, owner_id=tg_id):
                return self.db.get_code(code)
        log.error("could not create a unique renewal code for %s", tg_id)
        return None

    def trial_offer(self) -> tuple[int, int]:
        """(percent, hours): the first-purchase discount offered when a trial ends. 0 percent = no follow-up."""
        row = self.db.get_setting(TRIAL_OFFER_KEY)
        try:
            saved = json.loads(row["value"]) if row is not None else {}
            return int(saved.get("percent", 0)), int(saved.get("hours", TRIAL_OFFER_HOURS))
        except (ValueError, TypeError, AttributeError):
            return 0, TRIAL_OFFER_HOURS

    def set_trial_offer(self, percent: int, hours: int) -> None:
        self.db.set_setting(TRIAL_OFFER_KEY, json.dumps({"percent": percent, "hours": hours}))

    def welcome_offer(self, tg_id: int) -> sqlite3.Row | None:
        """The user's personal one-time discount for a first purchase, reusing one still valid."""
        percent, hours = self.trial_offer()
        if percent <= 0:
            return None
        existing = self.db.welcome_code(tg_id)
        if existing is not None:
            return existing
        expires = int(time.time()) + hours * 3600
        for _ in range(5):
            code = random_code(WELCOME_CODE_PREFIX, 7)
            if self.db.add_code(code, percent, max_uses=1, expires_at=expires, owner_id=tg_id):
                return self.db.get_code(code)
        log.error("could not create a unique first-purchase code for %s", tg_id)
        return None

    def reward_referrer(self, tg_id: int) -> tuple[int, str] | None:
        """On a referred user's first paid order, give the referrer a one-time discount code."""
        if self.cfg.referral_percent <= 0 or self.db.paid_orders_count(tg_id) != 1:
            return None
        referrer = self.db.claim_referral_reward(tg_id)
        if referrer is None:
            return None
        for _ in range(5):
            code = random_code("R")
            expires = int(time.time()) + REFERRAL_CODE_DAYS * 86400
            if self.db.add_code(code, self.cfg.referral_percent, max_uses=1, expires_at=expires, owner_id=referrer):
                return referrer, code
        log.error("could not create a unique referral code for %s", referrer)
        return None
