"""Telegram handlers. Business rules live in logic.py; wording lives in texts.py."""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import sqlite3
import time

from telegram import (
    Bot,
    BotCommand,
    BotCommandScopeChat,
    BotCommandScopeDefault,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    MenuButtonWebApp,
    Message,
    ReplyKeyboardMarkup,
    Update,
    WebAppInfo,
)
from telegram.constants import ChatMemberStatus, ParseMode
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from . import texts as T
from . import traffic
from .config import WALLET_MAX, WALLET_MIN, Config
from .db import DB
from .logic import (
    USDT_MINUTES,
    USDT_RATE_KEY,
    USDT_WATCH_HOURS,
    Shop,
    ShopError,
    apply_discount,
    reminder_reason,
    trial_followup_reason,
)
from .monitor import Endpoint, Monitor, MonitorError, Watcher, parse_target
from .panel import Panel, PanelError
from .tron import Transfer, Tron, TronError, usdt_for_toman
from .utils import en_digits, fa, qr_png, random_id
from .webapp import MiniApp

log = logging.getLogger(__name__)
HTML = ParseMode.HTML
Ctx = ContextTypes.DEFAULT_TYPE
# /start payloads the Mini App uses to hand a purchase over to the chat
DEEP_LINK = re.compile(r"(buy_\d+|renew_\d+(_\d+)?|trial)")
# /start ad_<name>: which ad brought a new user (Telegram allows up to 64 characters in total)
AD_LINK = re.compile(r"ad_([A-Za-z0-9_]{1,40})")
# Buttons only staff (admins and reviewers) may press: subscriptions made or renewed by hand
STAFF_ACTIONS = {"give", "givep", "giveok", "mren", "mrenp", "mrenok", "slink", "staffx"}
# Plan editor buttons (admins only)
PLAN_ACTIONS = {"pe", "pef", "pet", "pex"}

# USDT watcher: seconds between checks while a customer is paying, while only late payments can still
# come, with nothing to watch, and after TronGrid failed. Staff hear of failures lasting USDT_ALERT_AFTER.
USDT_POLL = 20
USDT_LATE_POLL = 60
USDT_IDLE = 20
USDT_RETRY = 60
USDT_ALERT_AFTER = 600
USDT_GRACE = 180  # a payment sent just before the deadline needs a minute or two to be confirmed
CLOCK_SLACK_MS = 60_000  # a transfer can't pay an order whose amount was given after it (allowing clock drift)
# Order states a found USDT payment still delivers from (approved and processing are handled already)
USDT_PAYABLE = ("draft", "awaiting_receipt", "pending", "expired", "cancelled", "rejected")
USDT_RATE_MIN, USDT_RATE_MAX = 1_000, 100_000_000

# Server checks from Iran: a failed check is repeated after MONITOR_RECHECK seconds to confirm it, and the
# admins hear when check-host itself has failed for MONITOR_ALERT_AFTER seconds.
MONITOR_RECHECK = 180
MONITOR_ALERT_AFTER = 3600
MONITOR_SEEN_KEY = "monitor_seen_up"  # settings: servers that answered at least once
MONITOR_TARGETS_KEY = "monitor_targets"  # settings: the last server list read from a subscription

# Health reports from the Iranian relay (tools/relay_check.py): the panel client its checks connect as,
# what they download through each config, and how often the bot looks for reports that stopped coming.
RELAY_MONITOR_EMAIL = "relay-monitor"
RELAY_REPORT_KEY = "relay_last_report"  # settings: the last report, for /tunnels and the watchdog
RELAY_TRAFFIC_KEY = "relay_traffic"  # settings: the relay's traffic allowance, see traffic.py
# Follow-ups: ending trials (/trialoffer) and unfinished orders (ORDER_REMINDER_MINUTES)
FOLLOWUP_EVERY = 600  # seconds between looks
TRIAL_FOLLOWUP_DAYS = 14  # a trial made longer ago than this is not followed up any more
ORDER_REMINDER_MAX_HOURS = 12  # an unfinished order older than this is not worth a reminder
ORDER_REMINDER_REST_HOURS = 24  # a customer gets one such reminder in this long, however many orders they leave
PAYING_HOURS = 2  # no discount offer this long after the card number was shown: the full price may be on its way
RELAY_DOWNLOAD_BYTES = 300_000
RELAY_MIN_SPEED = 50_000  # bytes per second
RELAY_WATCH_SECONDS = 300


def parse_plan_value(field: str, raw: str) -> float | int | str | None:
    """A new plan value typed by an admin, or None if it is not valid."""
    if field == "title":
        title = raw.strip()
        return title if 0 < len(title) <= 64 else None
    text = en_digits(raw.strip()).replace("٫", ".")
    try:
        if field == "gb":
            gb = float(text)
            return gb if 0 < gb <= 100000 else None
        if field == "days":
            days = int(text)
            return days if 0 < days <= 3650 else None
        if field in ("price", "reseller_price"):
            price = int(text.replace(",", "").replace("٬", ""))
            return price if price >= 0 else None
    except ValueError:
        return None
    return None
CANCEL_BUTTON = ("❌ انصراف", "staffx")


def inline(rows: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(text, callback_data=data) for text, data in row] for row in rows])


class SalesBot:
    def __init__(self, cfg: Config, db: DB, shop: Shop, panel: Panel):
        self.cfg = cfg
        self.db = db
        self.shop = shop
        self.panel = panel
        self.application: Application | None = None
        self.miniapp = MiniApp(self) if cfg.webapp_port else None
        self._tasks: list[asyncio.Task] = []
        self._done: set[tuple[int, int]] = set()  # confirmation messages already acted on
        self.tron = Tron(cfg.trongrid_api_key) if cfg.usdt_wallet else None
        self._usdt_failing_since: int | None = None
        self._usdt_alerted = False
        self.monitor = Monitor() if cfg.monitor_minutes else None
        self.watcher = Watcher(set(self._setting_json(MONITOR_SEEN_KEY) or []))
        self._monitor_failing_since: float | None = None
        self._monitor_alerted = False
        self._servers_running = False
        self._relay_paths: dict[str, bool] = {}  # config name -> working, from the relay's last report
        self._relay_stale_alerted = False
        self._relay_error_alerted = False

    # ---- setup -------------------------------------------------------------
    def build(self) -> Application:
        app = (
            Application.builder()
            .token(self.cfg.bot_token)
            .post_init(self._post_init)
            .post_shutdown(self._post_shutdown)
            .build()
        )
        # Only private chats, and only new messages: the bot is a channel admin (for the membership
        # check), so it also receives channel posts and edits that the handlers below must not see.
        private = filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE
        app.add_handler(CommandHandler("start", self.start, filters=private))
        app.add_handler(CommandHandler("cancel", self.cmd_cancel, filters=private))
        user_commands = {
            "buy": self.show_plans,
            "my": self.my_services,
            "trial": self.trial,
            "invite": self.referral,
            "help": self.guide,
            "support": self.support,
            "wallet": self.cmd_wallet,
        }
        for name, handler in user_commands.items():
            app.add_handler(CommandHandler(name, self._user_command(handler), filters=private))
        app.add_handler(CommandHandler("reseller", self._reseller_only(self.reseller_panel), filters=private))
        staff_commands = {
            "admin": self.cmd_admin,
            "pending": self.cmd_pending,
            "user": self.cmd_user,
            "give": self.cmd_give,
            "servers": self.cmd_servers,
            "tunnels": self.cmd_tunnels,
            "traffic": self.cmd_traffic,
            "stats": self.cmd_stats,
        }
        for name, handler in staff_commands.items():
            app.add_handler(CommandHandler(name, self._staff_only(handler), filters=private))
        admin_commands = {
            "plans": self.cmd_plans,
            "addplan": self.cmd_addplan,
            "delplan": self.cmd_delplan,
            "editplan": self.cmd_editplan,
            "codes": self.cmd_codes,
            "addcode": self.cmd_addcode,
            "delcode": self.cmd_delcode,
            "broadcast": self.cmd_broadcast,
            "inbounds": self.cmd_inbounds,
            "applylimit": self.cmd_applylimit,
            "adlink": self.cmd_adlink,
            "ads": self.cmd_ads,
            "usdtrate": self.cmd_usdtrate,
            "trialoffer": self.cmd_trialoffer,
            "resellers": self.cmd_resellers,
            "addreseller": self.cmd_addreseller,
            "delreseller": self.cmd_delreseller,
            "requests": self.cmd_requests,
        }
        for name, handler in admin_commands.items():
            app.add_handler(CommandHandler(name, self._admin_only(handler), filters=private))
        app.add_handler(CallbackQueryHandler(self.on_callback))
        app.add_handler(MessageHandler(private & (filters.PHOTO | filters.Document.IMAGE), self.on_media))
        app.add_handler(MessageHandler(private & filters.TEXT & ~filters.COMMAND, self.on_text))
        app.add_handler(
            MessageHandler(
                private & ~filters.COMMAND & ~filters.TEXT & ~filters.PHOTO & ~filters.Document.IMAGE, self.on_other
            )
        )
        app.add_error_handler(self.on_error)
        self.application = app
        return app

    async def _post_init(self, app: Application) -> None:
        self._tasks.append(asyncio.create_task(self._reminder_loop(app)))
        self._tasks.append(asyncio.create_task(self._followup_loop(app)))
        if self.cfg.backup_hours > 0:
            self._tasks.append(asyncio.create_task(self._backup_loop(app)))
        if self.monitor is not None:
            self._tasks.append(asyncio.create_task(self._monitor_loop(app)))
        if self.cfg.relay_secret:
            self._tasks.append(asyncio.create_task(self._relay_watch_loop(app)))
        if self.tron is not None:
            self._tasks.append(asyncio.create_task(self._usdt_loop(app)))
            if self.shop.usdt_rate() <= 0:
                log.info("USDT_WALLET is set; send /usdtrate <Toman per USDT> to the bot to offer USDT payments")
        log.info("bot @%s started; admins=%s", app.bot.username, sorted(self.cfg.admin_ids))
        if self.miniapp:
            await self._start_miniapp(app.bot)
        self._tasks.append(asyncio.create_task(self._set_profile(app.bot)))
        self._tasks.append(asyncio.create_task(self._warn_limit_behind_relay(app.bot)))

    async def _set_profile(self, bot: Bot) -> None:
        """Description, short description and command menus (users, reviewers, admins) in Telegram."""
        referral = self.cfg.referral_percent > 0
        user_menu = self._user_menu()
        steps = [
            ("description", bot.set_my_description(T.bot_description(self.cfg.brand, self.cfg.trial_enabled, referral))),
            ("short description", bot.set_my_short_description(T.bot_short_description(self.cfg.brand))),
            ("user commands", bot.set_my_commands(self._commands(user_menu), scope=BotCommandScopeDefault())),
        ]
        for reseller in self.db.reseller_ids():
            if not self.cfg.is_staff(reseller):
                menu = self._commands(T.RESELLER_COMMANDS + user_menu)
                steps.append((f"commands of {reseller}", bot.set_my_commands(menu, scope=BotCommandScopeChat(reseller))))
        for reviewer in sorted(self.cfg.reviewer_ids - self.cfg.admin_ids):
            menu = self._commands(T.REVIEWER_COMMANDS + user_menu)
            steps.append((f"commands of {reviewer}", bot.set_my_commands(menu, scope=BotCommandScopeChat(reviewer))))
        for admin in sorted(self.cfg.admin_ids):
            menu = self._commands(T.ADMIN_COMMANDS + user_menu)
            steps.append((f"commands of {admin}", bot.set_my_commands(menu, scope=BotCommandScopeChat(admin))))
        for what, call in steps:
            try:
                await call
            except TelegramError as exc:  # e.g. a staff member who never started the bot
                log.info("could not set the bot's %s: %s", what, exc)

    def _user_menu(self) -> list[tuple[str, str]]:
        shown = {"trial": self.cfg.trial_enabled, "wallet": self.cfg.wallet_enabled}
        return [(c, d) for c, d in T.USER_COMMANDS if shown.get(c, True)]

    @staticmethod
    def _commands(menu: list[tuple[str, str]]) -> list[BotCommand]:
        seen, commands = set(), []
        for command, description in menu:
            if command not in seen:
                seen.add(command)
                commands.append(BotCommand(command, description))
        return commands

    async def _start_miniapp(self, bot: Bot) -> None:
        # A broken Mini App must not take the shop down with it: log the problem and keep selling.
        try:
            await self.miniapp.start(bot)
        except Exception:
            log.exception("the Mini App web server did not start on port %s", self.cfg.webapp_port)
            return
        log.info("Mini App web server listening on port %s", self.cfg.webapp_port)
        if not self.cfg.webapp_url:
            return
        try:
            await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(T.MENU_BUTTON, WebAppInfo(self.cfg.webapp_url)))
        except TelegramError as exc:
            log.warning("could not set the menu button to the Mini App: %s", exc)

    async def _post_shutdown(self, app: Application) -> None:
        for task in self._tasks:
            task.cancel()
        if self.miniapp:
            await self.miniapp.stop()
        if self.tron is not None:
            await self.tron.close()
        if self.monitor is not None:
            await self.monitor.close()
        await self.panel.close()

    async def on_error(self, update: object, context: Ctx) -> None:
        log.error("unhandled error", exc_info=context.error)

    def _admin_only(self, handler):
        async def wrapped(update: Update, context: Ctx) -> None:
            if update.effective_user and self.cfg.is_admin(update.effective_user.id):
                await handler(update, context)

        return wrapped

    def _user_command(self, handler):
        """/buy, /my and the like: the same as the menu buttons, including the channel check."""

        async def wrapped(update: Update, context: Ctx) -> None:
            self._track(update)
            context.user_data.pop("state", None)
            if await self._require_member(update, context):
                await handler(update, context)

        return wrapped

    def _reseller_only(self, handler):
        async def wrapped(update: Update, context: Ctx) -> None:
            if update.effective_user and self.db.is_reseller(update.effective_user.id):
                self._track(update)
                context.user_data.pop("state", None)
                await handler(update, context)

        return wrapped

    def _staff_only(self, handler):
        async def wrapped(update: Update, context: Ctx) -> None:
            if update.effective_user and self.cfg.is_staff(update.effective_user.id):
                await handler(update, context)

        return wrapped

    # ---- shared helpers ----------------------------------------------------
    def main_menu(self, tg_id: int) -> ReplyKeyboardMarkup:
        rows = [[T.BTN_BUY, T.BTN_MY]]
        extras = [T.BTN_WALLET] * self.cfg.wallet_enabled + [T.BTN_TRIAL] * self.cfg.trial_enabled + [T.BTN_REF]
        reseller = self.db.is_reseller(tg_id)
        if self.cfg.reseller_signup and not reseller and not self.cfg.is_staff(tg_id):
            extras.append(T.BTN_RS_APPLY)
        rows += [extras[i : i + 2] for i in range(0, len(extras), 2)]
        rows.append([T.BTN_GUIDE, T.BTN_SUPPORT])
        if reseller:
            rows.append([T.BTN_RESELLER])
        if self.cfg.is_staff(tg_id):
            rows.append([T.BTN_ADMIN])
        return ReplyKeyboardMarkup([[KeyboardButton(t) for t in row] for row in rows], resize_keyboard=True)

    def _track(self, update: Update) -> None:
        user = update.effective_user
        if user:
            self.db.upsert_user(user.id, user.username, user.first_name)

    async def _is_member(self, bot: Bot, tg_id: int) -> bool:
        if not self.cfg.channel or self.cfg.is_staff(tg_id):
            return True
        try:
            member = await bot.get_chat_member(self.cfg.channel, tg_id)
        except TelegramError as exc:
            log.warning("channel check failed (is the bot an admin of %s?): %s", self.cfg.channel, exc)
            return True
        if member.status in (ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
            return True
        return member.status == ChatMemberStatus.RESTRICTED and bool(getattr(member, "is_member", False))

    async def _send_join_prompt(self, bot: Bot, chat_id: int) -> None:
        rows = []
        if self.cfg.channel_link:
            rows.append([InlineKeyboardButton("📢 عضویت در کانال", url=self.cfg.channel_link)])
        rows.append([InlineKeyboardButton("✅ عضو شدم", callback_data="join")])
        await bot.send_message(chat_id, T.JOIN_REQUIRED, reply_markup=InlineKeyboardMarkup(rows))

    async def _require_member(self, update: Update, context: Ctx) -> bool:
        if await self._is_member(context.bot, update.effective_user.id):
            return True
        await self._send_join_prompt(context.bot, update.effective_user.id)
        return False

    def _app_button(self, text: str = T.BTN_OPEN_APP) -> InlineKeyboardButton | None:
        """A button that opens the Mini App, if it is set up."""
        if not self.cfg.webapp_url:
            return None
        return InlineKeyboardButton(text, web_app=WebAppInfo(self.cfg.webapp_url))

    def _order_buttons(self, order: sqlite3.Row) -> InlineKeyboardMarkup:
        if order["kind"] == "topup":  # money into the wallet: no discount code, and not paid from the wallet
            pay = [(T.BTN_PAY_CARD, f"pay:{order['id']}")]
            if self.shop.usdt_ready():
                pay.append((T.BTN_PAY_USDT, f"usdt:{order['id']}"))
            return inline([pay, [("❌ انصراف", f"cancel:{order['id']}")]])
        rows = []
        if not order["discount_code"]:
            rows.append([("🏷 کد تخفیف دارم", f"disc:{order['id']}")])
        if self.cfg.wallet_enabled and 0 < order["final_price"] <= self.db.balance(order["tg_id"]):
            rows.append([(T.BTN_WALLET_PAY, f"wpay:{order['id']}")])
        if order["final_price"] > 0 and self.shop.usdt_ready():
            rows.append([(T.BTN_PAY_CARD, f"pay:{order['id']}"), (T.BTN_PAY_USDT, f"usdt:{order['id']}")])
            rows.append([("❌ انصراف", f"cancel:{order['id']}")])
        else:
            rows.append([("💳 پرداخت", f"pay:{order['id']}"), ("❌ انصراف", f"cancel:{order['id']}")])
        return inline(rows)

    async def _send_link(self, bot: Bot, chat_id: int, service: sqlite3.Row, text: str) -> None:
        app_button = self._app_button()
        markup = InlineKeyboardMarkup([[app_button]]) if app_button else None
        await bot.send_message(chat_id, text, parse_mode=HTML, disable_web_page_preview=True, reply_markup=markup)
        try:
            await bot.send_photo(chat_id, qr_png(self.shop.sub_link(service)), caption=T.QR_CAPTION)
        except Exception:  # the link was already sent; a missing QR is not worth failing the delivery
            log.exception("could not send QR code")

    def _own_order(self, order_id: int, tg_id: int) -> sqlite3.Row | None:
        order = self.db.get_order(order_id)
        return order if order is not None and order["tg_id"] == tg_id else None

    def _own_service(self, service_id: int, tg_id: int) -> sqlite3.Row | None:
        service = self.db.get_service(service_id)
        if service is None or service["tg_id"] != tg_id or not service["active"] or service["reseller_id"] is not None:
            return None  # a reseller's customers' subscriptions are handled in the reseller panel only
        return service

    # ---- user entry points -------------------------------------------------
    async def start(self, update: Update, context: Ctx) -> None:
        user = update.effective_user
        is_new = self.db.upsert_user(user.id, user.username, user.first_name)
        arg = context.args[0] if context.args else ""
        if is_new and arg.startswith("ref_") and arg[4:].isdigit():
            self.db.add_referral(int(arg[4:]), user.id)
        ad = AD_LINK.fullmatch(arg)
        if is_new and ad:
            self.db.set_source(user.id, ad.group(1).lower())
        action = arg if DEEP_LINK.fullmatch(arg) else ""
        context.user_data.clear()
        if not await self._is_member(context.bot, user.id):
            if action:
                context.user_data["after_join"] = action  # carried out once the user has joined
            await self._send_join_prompt(context.bot, user.id)
            return
        if is_new or not action:
            await update.effective_message.reply_text(
                T.welcome(self.cfg.brand), parse_mode=HTML, reply_markup=self.main_menu(user.id)
            )
        if action:
            await self._run_deep_link(context.bot, user.id, action)

    async def _run_deep_link(self, bot: Bot, user_id: int, action: str) -> None:
        """Continue in the chat what the user started in the Mini App (see DEEP_LINK)."""
        kind, *numbers = action.split("_")
        if kind == "trial":
            await self._give_trial(bot, user_id)
        elif kind == "buy":
            await self._order_in_chat(bot, user_id, int(numbers[0]), None)
        elif kind == "renew" and len(numbers) == 2:
            await self._order_in_chat(bot, user_id, int(numbers[1]), int(numbers[0]))
        elif kind == "renew":
            await self._send_renew_choices(bot, user_id, int(numbers[0]))

    async def cmd_cancel(self, update: Update, context: Ctx) -> None:
        context.user_data.clear()
        await update.effective_message.reply_text(T.CANCELLED, reply_markup=self.main_menu(update.effective_user.id))

    async def on_text(self, update: Update, context: Ctx) -> None:
        self._track(update)
        user_id = update.effective_user.id
        text = update.message.text.strip()
        routes = {
            T.BTN_BUY: self.show_plans,
            T.BTN_MY: self.my_services,
            T.BTN_TRIAL: self.trial,
            T.BTN_REF: self.referral,
            T.BTN_GUIDE: self.guide,
            T.BTN_SUPPORT: self.support,
        }
        if self.cfg.wallet_enabled:
            routes[T.BTN_WALLET] = self.wallet
        if self.cfg.is_staff(user_id):
            routes[T.BTN_ADMIN] = self.cmd_admin
        reseller = self.db.is_reseller(user_id)
        if reseller:
            routes[T.BTN_RESELLER] = self.reseller_panel
        routes[T.BTN_RS_APPLY] = self.reseller_apply
        handler = routes.get(text)
        state = context.user_data.get("state")
        if handler is None and state == "rs_apply":
            await self._rs_apply_note(update, context, text)
            return
        if handler is None and state == "rs_name" and reseller:
            await self._rs_name(update, context, text)
            return
        if handler is None and state == "rs_find" and reseller:
            context.user_data.pop("state", None)
            await self._rs_send_list(context.bot, user_id, 0, query=text[: T.RESELLER_NAME_MAX])
            return
        if handler is None and state == "topup":
            await self._topup_amount(update, context, text)
            return
        if handler is None and state == "code":
            await self._apply_code(update, context, text)
            return
        if handler is None and state == "planedit" and self.cfg.is_admin(user_id):
            await self._save_plan_value(update, context, text)
            return
        if handler is None and state == "broadcast" and self.cfg.is_admin(user_id):
            await self._broadcast_preview(update, context)
            return
        context.user_data.pop("state", None)
        if handler is None:
            await update.message.reply_text(T.UNKNOWN, reply_markup=self.main_menu(user_id))
            return
        if text not in (T.BTN_ADMIN, T.BTN_RESELLER) and not await self._require_member(update, context):
            return
        await handler(update, context)

    async def on_media(self, update: Update, context: Ctx) -> None:
        self._track(update)
        user_id = update.effective_user.id
        message = update.message
        if context.user_data.get("state") == "broadcast" and self.cfg.is_admin(user_id):
            await self._broadcast_preview(update, context)
            return
        order = self.db.latest_awaiting_receipt(user_id, expired_since=int(time.time()) - USDT_WATCH_HOURS * 3600)
        if order is None:
            await message.reply_text(T.NO_ORDER_FOR_RECEIPT)
            return
        if message.photo:
            file_id, kind = message.photo[-1].file_id, "photo"
        else:
            file_id, kind = message.document.file_id, "document"
        if not self.db.set_receipt(order["id"], file_id, kind):
            await message.reply_text(T.RECEIPT_ALREADY)
            return
        context.user_data.pop("state", None)
        await message.reply_text(T.RECEIPT_RECEIVED_TOPUP if order["kind"] == "topup" else T.RECEIPT_RECEIVED)
        await self._notify_staff(context.bot, order["id"])

    async def on_other(self, update: Update, context: Ctx) -> None:
        self._track(update)
        if context.user_data.get("state") == "broadcast" and self.cfg.is_admin(update.effective_user.id):
            await self._broadcast_preview(update, context)

    async def show_plans(self, update: Update, context: Ctx) -> None:
        plans = self.db.list_plans()
        if not plans:
            await update.effective_message.reply_text(T.NO_PLANS)
            return
        rows = [[(T.plan_button(p), f"buy:{p['id']}")] for p in plans]
        await update.effective_message.reply_text(T.CHOOSE_PLAN, reply_markup=inline(rows))

    async def my_services(self, update: Update, context: Ctx) -> None:
        services = self.db.user_services(update.effective_user.id)
        if not services:
            await update.effective_message.reply_text(T.NO_SERVICES)
            return
        for service in services:
            plan = self.db.get_plan(service["plan_id"]) if service["plan_id"] else None
            title = T.plan_title(plan, service)
            try:
                text = T.service_info(title, await self.shop.status(service))
            except PanelError as exc:
                log.warning("status of %s failed: %s", service["email"], exc)
                text = T.service_unavailable(title)
            buttons = [("🔗 لینک اشتراک", f"svc:{service['id']}:link")]
            if not service["is_trial"]:
                buttons.append(("🔄 تمدید", f"svc:{service['id']}:renew"))
            markup = inline([buttons])
            app_button = self._app_button()
            if app_button:
                markup = InlineKeyboardMarkup([*markup.inline_keyboard, [app_button]])
            await update.effective_message.reply_text(text, parse_mode=HTML, reply_markup=markup)

    async def trial(self, update: Update, context: Ctx) -> None:
        await self._give_trial(context.bot, update.effective_user.id)

    async def _give_trial(self, bot: Bot, user_id: int, tell_errors: bool = True) -> tuple[bool, str]:
        """Create the user's free trial and send its link. Returns (created, reason if not)."""
        if not self.cfg.trial_enabled:
            reason = T.TRIAL_DISABLED
        else:
            try:
                service = await self.shop.create_trial(user_id)
            except ShopError as exc:
                reason = str(exc)
            except PanelError as exc:
                log.error("trial for %s failed: %s", user_id, exc)
                reason = T.TEMP_ERROR
            else:
                text = T.service_ready(
                    None, self.shop.sub_link(service), False, self.cfg.trial_gb, self.cfg.trial_days, self.cfg.ip_limit
                )
                try:
                    await self._send_link(bot, user_id, service, text)
                except Forbidden:
                    self.db.mark_blocked(user_id)
                except TelegramError as exc:  # the trial exists either way; "my subscriptions" shows it
                    log.warning("could not send the trial of %s: %s", user_id, exc)
                return True, ""
        if tell_errors:
            await bot.send_message(user_id, reason)
        return False, reason

    async def referral(self, update: Update, context: Ctx) -> None:
        user_id = update.effective_user.id
        link = f"https://t.me/{context.bot.username}?start=ref_{user_id}"
        joined, bought = self.db.referral_stats(user_id)
        codes = self.db.user_reward_codes(user_id)
        await update.effective_message.reply_text(
            T.referral_text(link, joined, bought, self.cfg.referral_percent, codes),
            parse_mode=HTML,
            disable_web_page_preview=True,
        )

    async def guide(self, update: Update, context: Ctx) -> None:
        await update.effective_message.reply_text(T.GUIDE + T.devices_rule(self.cfg.ip_limit), parse_mode=HTML)

    async def support(self, update: Update, context: Ctx) -> None:
        await update.effective_message.reply_text(T.support_text(self.cfg.support), parse_mode=HTML)

    # ---- callbacks ---------------------------------------------------------
    async def on_callback(self, update: Update, context: Ctx) -> None:
        query = update.callback_query
        self._track(update)
        user_id = query.from_user.id
        action, _, rest = (query.data or "").partition(":")
        try:
            if action == "join":
                await self._cb_join(update, context)
            elif action == "buy":
                await self._cb_buy(update, context, int(rest))
            elif action == "svc":
                service_id, what = rest.split(":")
                await self._cb_service(update, context, int(service_id), what)
            elif action == "renew":
                service_id, plan_id = rest.split(":")
                await self._cb_renew(update, context, int(service_id), int(plan_id))
            elif action == "disc":
                await self._cb_discount(update, context, int(rest))
            elif action == "pay":
                await self._cb_pay(update, context, int(rest))
            elif action == "usdt":
                await self._cb_usdt(update, context, int(rest))
            elif action == "wpay":
                await self._cb_wallet_pay(update, context, int(rest))
            elif action == "topup":
                await self._cb_topup(update, context, rest)
            elif action == "plans":
                await query.answer()
                await self.show_plans(update, context)
            elif action == "utx" and self.cfg.is_staff(user_id):
                transfer_id, order_id = rest.split(":")
                await self._cb_usdt_assign(update, context, int(transfer_id), int(order_id))
            elif action == "cancel":
                await self._cb_cancel(update, context, int(rest))
            elif action in ("ok", "no") and self.cfg.is_staff(user_id):
                await self._cb_decide(update, context, int(rest), approve=(action == "ok"))
            elif action in STAFF_ACTIONS and self.cfg.is_staff(user_id):
                await self._cb_staff(update, context, action, rest)
            elif action in PLAN_ACTIONS and self.cfg.is_admin(user_id):
                await self._cb_plan(update, context, action, rest)
            elif action == "srv" and self.cfg.is_staff(user_id):
                await self._cb_servers(update, context)
            elif action == "bc" and self.cfg.is_admin(user_id):
                await self._cb_broadcast(update, context, rest)
            elif action == "rsa" and self.cfg.is_admin(user_id):
                await self._cb_reseller_request(update, context, rest)
            elif action == "rs" and self.db.is_reseller(user_id):
                await self._cb_reseller(update, context, rest)
            else:
                await query.answer()
        except ValueError:
            await query.answer(T.INVALID, show_alert=True)

    async def _cb_join(self, update: Update, context: Ctx) -> None:
        query = update.callback_query
        if not await self._is_member(context.bot, query.from_user.id):
            await query.answer(T.NOT_JOINED_YET, show_alert=True)
            return
        await query.answer("✅")
        await query.message.reply_text(
            T.welcome(self.cfg.brand), parse_mode=HTML, reply_markup=self.main_menu(query.from_user.id)
        )
        action = context.user_data.pop("after_join", "")
        if action:
            await self._run_deep_link(context.bot, query.from_user.id, action)

    # ---- orders ------------------------------------------------------------
    def _order_problem(self, user_id: int, plan_id: int, service_id: int | None) -> str | None:
        """Why this order can't be placed, or None."""
        if service_id is not None:
            service = self._own_service(service_id, user_id)
            if service is None or service["is_trial"]:
                return T.NOT_YOURS
        plan = self.db.get_plan(plan_id)
        if plan is None or not plan["active"]:
            return T.PLAN_GONE
        return None

    def _create_order(self, user_id: int, plan_id: int, service_id: int | None) -> sqlite3.Row:
        plan = self.db.get_plan(plan_id)
        kind = "new" if service_id is None else "renew"
        order_id = self.db.create_order(
            user_id, plan_id, kind, int(plan["price"]), service_id, gb=float(plan["gb"]), days=int(plan["days"])
        )
        order = self.db.get_order(order_id)
        return self._apply_personal_code(order)

    def _apply_personal_code(self, order: sqlite3.Row) -> sqlite3.Row:
        """Put the user's own discount on the order by itself: the renewal discount (from an expiry
        reminder) on a renewal, the first-purchase discount (from a trial's follow-up) on a new subscription."""
        user_id = order["tg_id"]
        code = self.db.renewal_code(user_id) if order["kind"] == "renew" else self.db.welcome_code(user_id)
        if code is None:
            return order
        try:
            percent = self.shop.check_code(code["code"], order["tg_id"])
        except ShopError:
            return order
        self.db.set_order_discount(order["id"], code["code"], apply_discount(int(order["price"]), percent))
        return self.db.get_order(order["id"])

    async def _post_order(self, bot: Bot, chat_id: int, order: sqlite3.Row) -> None:
        plan = self.db.get_plan(order["plan_id"])
        text = T.order_summary(order, plan, self.cfg.ip_limit)
        balance = self.db.balance(order["tg_id"]) if self.cfg.wallet_enabled else 0
        if balance > 0 and order["final_price"] > 0:
            text += T.wallet_line(balance, balance >= order["final_price"])
        await bot.send_message(chat_id, text, parse_mode=HTML, reply_markup=self._order_buttons(order))

    async def _order_in_chat(self, bot: Bot, user_id: int, plan_id: int, service_id: int | None) -> None:
        problem = self._order_problem(user_id, plan_id, service_id)
        if problem:
            await bot.send_message(user_id, problem)
            return
        await self._post_order(bot, user_id, self._create_order(user_id, plan_id, service_id))

    async def _send_renew_choices(self, bot: Bot, chat_id: int, service_id: int) -> None:
        service = self._own_service(service_id, chat_id)
        if service is None or service["is_trial"]:
            await bot.send_message(chat_id, T.NOT_YOURS)
            return
        plans = self.db.list_plans()
        if not plans:
            await bot.send_message(chat_id, T.NO_PLANS)
            return
        rows = [[(T.plan_button(p), f"renew:{service_id}:{p['id']}")] for p in plans]
        await bot.send_message(chat_id, T.CHOOSE_RENEW_PLAN, reply_markup=inline(rows))

    async def _cb_buy(self, update: Update, context: Ctx, plan_id: int) -> None:
        query = update.callback_query
        if not await self._require_member(update, context):
            await query.answer()
            return
        problem = self._order_problem(query.from_user.id, plan_id, None)
        if problem:
            await query.answer(problem, show_alert=True)
            return
        order = self._create_order(query.from_user.id, plan_id, None)
        await query.answer()
        await self._post_order(context.bot, query.message.chat_id, order)

    async def _cb_service(self, update: Update, context: Ctx, service_id: int, what: str) -> None:
        query = update.callback_query
        service = self._own_service(service_id, query.from_user.id)
        if service is None:
            await query.answer(T.NOT_YOURS, show_alert=True)
            return
        await query.answer()
        if what == "link":
            link = self.shop.sub_link(service)
            text = f"🔗 لینک اشتراک (برای کپی روش بزن):\n<code>{html.escape(link)}</code>"
            await self._send_link(context.bot, query.from_user.id, service, text)
        elif what == "renew" and not service["is_trial"]:
            await self._send_renew_choices(context.bot, query.from_user.id, service_id)

    async def _cb_renew(self, update: Update, context: Ctx, service_id: int, plan_id: int) -> None:
        query = update.callback_query
        problem = self._order_problem(query.from_user.id, plan_id, service_id)
        if problem:
            await query.answer(problem, show_alert=True)
            return
        order = self._create_order(query.from_user.id, plan_id, service_id)
        await query.answer()
        await self._post_order(context.bot, query.message.chat_id, order)

    async def _cb_discount(self, update: Update, context: Ctx, order_id: int) -> None:
        query = update.callback_query
        order = self._own_order(order_id, query.from_user.id)
        if order is None or order["status"] != "draft" or order["discount_code"] or order["kind"] == "topup":
            await query.answer(T.ORDER_NOT_EDITABLE, show_alert=True)
            return
        context.user_data["state"] = "code"
        context.user_data["order"] = order_id
        await query.answer()
        await query.message.reply_text(T.ASK_CODE)

    async def _apply_code(self, update: Update, context: Ctx, text: str) -> None:
        user_id = update.effective_user.id
        order_id = context.user_data.pop("order", None)
        context.user_data.pop("state", None)
        order = self._own_order(order_id, user_id) if order_id else None
        if order is None or order["status"] != "draft" or order["kind"] == "topup":
            await update.message.reply_text(T.ORDER_NOT_EDITABLE)
            return
        code = en_digits(text).strip().upper()
        try:
            percent = self.shop.check_code(code, user_id)
        except ShopError as exc:
            await update.message.reply_text(str(exc), reply_markup=self._order_buttons(order))
            return
        final_price = apply_discount(int(order["price"]), percent)
        self.db.set_order_discount(order_id, code, final_price)
        order = self.db.get_order(order_id)
        await update.message.reply_text(
            T.code_applied(percent, final_price), parse_mode=HTML, reply_markup=self._order_buttons(order)
        )

    async def _cb_pay(self, update: Update, context: Ctx, order_id: int) -> None:
        query = update.callback_query
        user_id = query.from_user.id
        order = self._own_order(order_id, user_id)
        if order is None or order["status"] not in ("draft", "awaiting_receipt"):
            await query.answer(T.ORDER_NOT_EDITABLE, show_alert=True)
            return
        context.user_data.pop("state", None)
        if order["final_price"] == 0:
            # Fully discounted: nothing to pay, deliver straight away.
            if not self.db.move_order(order_id, "processing", ("draft", "awaiting_receipt")):
                await query.answer(T.ORDER_NOT_EDITABLE, show_alert=True)
                return
            await query.answer()
            try:
                await self._deliver(context.bot, order_id, admin_id=None)
            except (ShopError, PanelError) as exc:
                log.error("free order %s failed: %s", order_id, exc)
                await query.message.reply_text(T.DELIVERY_FAILED_USER)
                await self._notify_staff(context.bot, order_id, error=str(exc))
            return
        self.db.move_order(order_id, "awaiting_receipt", ("draft",))
        self.db.set_pay_method(order_id, "card")  # an amount given for USDT before is still accepted
        await query.answer()
        await query.message.reply_text(
            T.payment_info(int(order["final_price"]), self.cfg.card_number, self.cfg.card_holder),
            parse_mode=HTML,
            reply_markup=inline([[("❌ انصراف", f"cancel:{order_id}")]]),
        )

    async def _cb_usdt(self, update: Update, context: Ctx, order_id: int) -> None:
        """Pay with USDT: the order gets its own exact amount, and the watcher delivers once it arrives."""
        query = update.callback_query
        order = self._own_order(order_id, query.from_user.id)
        if order is None or order["status"] not in ("draft", "awaiting_receipt") or order["final_price"] <= 0:
            await query.answer(T.ORDER_NOT_EDITABLE, show_alert=True)
            return
        if not self.shop.usdt_ready():
            await query.answer(T.USDT_OFF, show_alert=True)
            return
        context.user_data.pop("state", None)
        if self.shop.usdt_quote_open(order):
            self.db.set_pay_method(order_id, "usdt")  # pressed again: same amount, same deadline
        elif self.shop.quote_usdt(order) is None:
            await query.answer(T.TEMP_ERROR, show_alert=True)
            return
        order = self.db.get_order(order_id)
        await query.answer()
        await query.message.reply_text(
            T.usdt_payment(
                order_id,
                int(order["usdt_amount"]),
                int(order["final_price"]),
                self.cfg.usdt_wallet,
                self.shop.usdt_deadline(order),
                USDT_MINUTES,
                topup=order["kind"] == "topup",
            ),
            parse_mode=HTML,
            reply_markup=inline([[("❌ انصراف", f"cancel:{order_id}")]]),
        )

    async def _cb_cancel(self, update: Update, context: Ctx, order_id: int) -> None:
        query = update.callback_query
        order = self._own_order(order_id, query.from_user.id)
        if order is None or not self.db.move_order(order_id, "cancelled", ("draft", "awaiting_receipt")):
            await query.answer(T.ORDER_NOT_EDITABLE, show_alert=True)
            return
        context.user_data.pop("state", None)
        await query.answer()
        await query.message.reply_text(T.ORDER_CANCELLED)

    # ---- the wallet ----------------------------------------------------------
    # A customer tops the wallet up with an order of its own kind ('topup'), paid like any other: a card
    # receipt the staff approve, or USDT. An order of a subscription can then be paid from it at once.
    async def cmd_wallet(self, update: Update, context: Ctx) -> None:
        """/wallet: one's own wallet. /wallet USER [+AMOUNT | -AMOUNT [NOTE]] (admins): a customer's."""
        if context.args and self.cfg.is_admin(update.effective_user.id):
            await self._staff_wallet(update, context)
        else:
            await self.wallet(update, context)

    async def wallet(self, update: Update, context: Ctx) -> None:
        message = update.effective_message
        if not self.cfg.wallet_enabled:
            await message.reply_text(T.WALLET_OFF)
            return
        user_id = update.effective_user.id
        amounts = [(T.topup_button(amount), f"topup:{amount}") for amount in self.cfg.wallet_topups]
        rows = [amounts[i : i + 2] for i in range(0, len(amounts), 2)] + [[(T.BTN_TOPUP_CUSTOM, "topup:custom")]]
        await message.reply_text(
            T.wallet_info(self.db.balance(user_id), self.db.balance_entries(user_id)),
            parse_mode=HTML,
            reply_markup=inline(rows),
        )

    async def _cb_topup(self, update: Update, context: Ctx, rest: str) -> None:
        query = update.callback_query
        if not self.cfg.wallet_enabled:
            await query.answer(T.WALLET_OFF, show_alert=True)
            return
        if rest == "custom":
            context.user_data["state"] = "topup"
            await query.answer()
            await query.message.reply_text(T.ASK_TOPUP, parse_mode=HTML)
            return
        amount = int(rest)
        context.user_data.pop("state", None)
        await query.answer()
        await self._start_topup(context.bot, query.from_user.id, amount)

    async def _topup_amount(self, update: Update, context: Ctx, text: str) -> None:
        """The amount typed after "another amount"."""
        raw = en_digits(text)
        for extra in (",", "٬", "،", " ", "تومان", "تومن"):
            raw = raw.replace(extra, "")
        if not (raw.isascii() and raw.isdigit() and len(raw) <= 12) or not WALLET_MIN <= int(raw) <= WALLET_MAX:
            await update.message.reply_text(T.TOPUP_LIMITS)  # still waiting for an amount
            return
        context.user_data.pop("state", None)
        await self._start_topup(context.bot, update.effective_user.id, int(raw))

    async def _start_topup(self, bot: Bot, user_id: int, amount: int) -> None:
        if not WALLET_MIN <= amount <= WALLET_MAX:
            await bot.send_message(user_id, T.TOPUP_LIMITS)
            return
        order = self.db.get_order(self.db.create_order(user_id, 0, "topup", amount))
        await bot.send_message(user_id, T.topup_summary(order), parse_mode=HTML, reply_markup=self._order_buttons(order))

    async def _cb_wallet_pay(self, update: Update, context: Ctx, order_id: int) -> None:
        """Pay an order from the wallet and deliver it at once."""
        query = update.callback_query
        user_id = query.from_user.id
        order = self._own_order(order_id, user_id)
        if (
            order is None
            or not self.cfg.wallet_enabled
            or order["kind"] not in ("new", "renew")
            or order["status"] not in ("draft", "awaiting_receipt")
        ):
            await query.answer(T.ORDER_NOT_EDITABLE, show_alert=True)
            return
        context.user_data.pop("state", None)
        if not self.db.pay_from_balance(order_id, user_id):
            await query.answer(T.WALLET_SHORT, show_alert=True)
            return
        await query.answer()
        try:
            await self._deliver(context.bot, order_id, admin_id=None)
        except (ShopError, PanelError) as exc:
            # The money stays taken and the order waits for the staff: approving it delivers it once the
            # fault is fixed, rejecting it puts the money back in the wallet.
            log.error("order %s paid from the wallet failed: %s", order_id, exc)
            await query.message.reply_text(T.DELIVERY_FAILED_USER)
            await self._notify_staff(context.bot, order_id, error=str(exc))
            return
        _, caption = self._receipt_caption(order_id)
        await self._tell_admins(context.bot, T.wallet_sale(caption), actor_id=0)

    async def _staff_wallet(self, update: Update, context: Ctx) -> None:
        message = update.effective_message
        staff = update.effective_user
        args = [en_digits(arg) for arg in context.args]
        customer = self.db.find_user(args[0])
        if customer is None:
            await message.reply_text(T.WALLET_NO_USER)
            return
        if len(args) == 1:
            text = T.wallet_staff_view(customer, self.db.balance(customer["tg_id"]), self.db.balance_entries(customer["tg_id"], 10))
            await message.reply_text(text, parse_mode=HTML)
            return
        change = re.fullmatch(r"([+-])(\d{1,9})", args[1].replace(",", "").replace("٬", ""))
        if change is None or not 0 < int(change.group(2)) <= WALLET_MAX:
            await message.reply_text(T.WALLET_STAFF_USAGE, parse_mode=HTML)
            return
        amount = int(change.group(2)) * (1 if change.group(1) == "+" else -1)
        note = " ".join(context.args[2:])[:200] or None
        balance = self.db.change_balance(customer["tg_id"], amount, staff.id, note)
        if balance is None:
            await message.reply_text(T.WALLET_STAFF_SHORT)
            return
        await message.reply_text(T.wallet_staff_done(customer, amount, balance), parse_mode=HTML)
        try:
            await context.bot.send_message(customer["tg_id"], T.wallet_changed(amount, balance, note), parse_mode=HTML)
        except Forbidden:
            self.db.mark_blocked(customer["tg_id"])
        except TelegramError as exc:
            log.info("could not tell %s of the wallet change: %s", customer["tg_id"], exc)
        by = staff.first_name or str(staff.id)
        await self._tell_admins(context.bot, T.wallet_audit(customer, amount, balance, note, by), actor_id=staff.id)

    # ---- Mini App actions (called by webapp.py) ----------------------------
    # Each returns {"result": ...} for the page:
    #   "sent"    the order summary is waiting in the chat
    #   "created" the free trial was made (the page reloads to show it)
    #   "join"    the user must join the channel first; the bot asked them in the chat
    #   "start"   the bot can't message this user yet; the page opens a /start link instead
    #   "error"   with a "message" to show
    def _after_join(self, user_id: int, action: str) -> None:
        if self.application is not None:
            self.application.user_data[user_id]["after_join"] = action

    async def app_order(self, bot: Bot, user_id: int, plan_id: int, service_id: int | None) -> dict:
        if self.db.get_user(user_id) is None:
            return {"result": "start"}
        problem = self._order_problem(user_id, plan_id, service_id)
        if problem:
            return {"result": "error", "message": problem}
        try:
            if not await self._is_member(bot, user_id):
                self._after_join(user_id, f"buy_{plan_id}" if service_id is None else f"renew_{service_id}_{plan_id}")
                await self._send_join_prompt(bot, user_id)
                return {"result": "join"}
            await self._post_order(bot, user_id, self._create_order(user_id, plan_id, service_id))
        except Forbidden:
            return {"result": "start"}
        except TelegramError as exc:
            log.warning("mini app order of %s failed: %s", user_id, exc)
            return {"result": "error", "message": T.TEMP_ERROR}
        return {"result": "sent"}

    async def app_trial(self, bot: Bot, user_id: int) -> dict:
        if self.db.get_user(user_id) is None:
            return {"result": "start"}
        if not self.cfg.trial_enabled:
            return {"result": "error", "message": T.TRIAL_DISABLED}
        try:
            if not await self._is_member(bot, user_id):
                self._after_join(user_id, "trial")
                await self._send_join_prompt(bot, user_id)
                return {"result": "join"}
        except Forbidden:
            return {"result": "start"}
        except TelegramError as exc:
            log.warning("mini app trial of %s failed: %s", user_id, exc)
            return {"result": "error", "message": T.TEMP_ERROR}
        created, reason = await self._give_trial(bot, user_id, tell_errors=False)
        return {"result": "created"} if created else {"result": "error", "message": reason}

    # ---- delivery and admin decisions --------------------------------------
    async def _deliver(self, bot: Bot, order_id: int, admin_id: int | None) -> None:
        result = await self.shop.fulfil(order_id, admin_id)
        order = self.db.get_order(order_id)
        if order["kind"] == "topup":  # the money is in the wallet: say so, with a way on to the plans
            try:
                await bot.send_message(
                    order["tg_id"],
                    T.topup_done(int(order["final_price"]), result.balance),
                    parse_mode=HTML,
                    reply_markup=inline([[(T.BTN_BUY, "plans")]]),
                )
            except Forbidden:
                self.db.mark_blocked(order["tg_id"])
            except TelegramError as exc:
                log.warning("could not tell %s of top-up %s: %s", order["tg_id"], order_id, exc)
            return
        plan = self._as_ordered(self.db.get_plan(order["plan_id"]), order)
        link = self.shop.sub_link(result.service)
        text = T.service_ready(plan, link, renewed=not result.created, devices=self.cfg.ip_limit)
        # The order is already approved at this point, so a failed message must not undo it:
        # the user can still get the link from "my subscriptions".
        try:
            await self._send_link(bot, order["tg_id"], result.service, text)
        except Forbidden:
            self.db.mark_blocked(order["tg_id"])
        except TelegramError as exc:
            log.warning("could not send order %s to %s: %s", order_id, order["tg_id"], exc)
        if result.referral:
            referrer, code = result.referral
            try:
                await bot.send_message(
                    referrer, T.referral_reward(code, self.cfg.referral_percent), parse_mode=HTML
                )
            except TelegramError as exc:
                log.info("could not notify referrer %s: %s", referrer, exc)

    def _receipt_caption(self, order_id: int) -> tuple[sqlite3.Row, str]:
        order = self.db.get_order(order_id)
        return order, T.receipt_caption(order, self.db.get_plan(order["plan_id"]), self.db.get_user(order["tg_id"]))

    async def _notify_staff(self, bot: Bot, order_id: int, error: str | None = None, only: int | None = None) -> None:
        """Send a receipt with approve/reject buttons to all staff (or to one person, for /pending)."""
        order, caption = self._receipt_caption(order_id)
        if error:
            caption += "\n\n" + T.fulfil_error(error)
        buttons = inline([[("✅ تأیید", f"ok:{order_id}"), ("❌ رد", f"no:{order_id}")]])
        targets = [only] if only is not None else sorted(self.cfg.admin_ids | self.cfg.reviewer_ids)
        for chat_id in targets:
            try:
                if order["receipt_kind"] == "photo":
                    sent = await bot.send_photo(
                        chat_id, order["receipt_file_id"], caption=caption, parse_mode=HTML, reply_markup=buttons
                    )
                elif order["receipt_kind"] == "document":
                    sent = await bot.send_document(
                        chat_id, order["receipt_file_id"], caption=caption, parse_mode=HTML, reply_markup=buttons
                    )
                else:
                    sent = await bot.send_message(chat_id, caption, parse_mode=HTML, reply_markup=buttons)
            except TelegramError as exc:
                log.warning("could not send a receipt to %s (has this staff member started the bot?): %s", chat_id, exc)
                continue
            self.db.add_receipt_message(order_id, chat_id, sent.message_id)

    async def _close_receipts(self, bot: Bot, order_id: int, suffix: str, pressed: Message | None) -> None:
        """Mark the other staff copies of a receipt as handled, so nobody handles it twice."""
        order, caption = self._receipt_caption(order_id)
        skip = (pressed.chat_id, pressed.message_id) if pressed is not None else None
        for row in self.db.receipt_messages(order_id):
            if (row["chat_id"], row["message_id"]) == skip:
                continue
            try:  # editing without reply_markup also removes the buttons
                if order["receipt_kind"] in ("photo", "document"):
                    await bot.edit_message_caption(
                        chat_id=row["chat_id"], message_id=row["message_id"], caption=caption + suffix, parse_mode=HTML
                    )
                else:
                    await bot.edit_message_text(
                        caption + suffix, chat_id=row["chat_id"], message_id=row["message_id"], parse_mode=HTML
                    )
            except TelegramError:
                pass  # deleted, too old to edit, or already marked

    async def _mark_decided(self, message: Message | None, suffix: str) -> None:
        if message is None:
            return
        try:
            if message.caption is not None:
                await message.edit_caption(caption=(message.caption_html or "") + suffix, parse_mode=HTML)
            else:
                await message.edit_text((message.text_html or "") + suffix, parse_mode=HTML)
        except BadRequest:
            try:
                await message.edit_reply_markup(reply_markup=None)
            except BadRequest:
                pass

    async def _cb_decide(self, update: Update, context: Ctx, order_id: int, approve: bool) -> None:
        query = update.callback_query
        admin = query.from_user
        if approve:
            if not self.db.move_order(order_id, "processing", ("pending",)):
                await query.answer(T.ALREADY_HANDLED, show_alert=True)
                return
            await query.answer("در حال انجام…")
            try:
                await self._deliver(context.bot, order_id, admin_id=admin.id)
            except (ShopError, PanelError) as exc:
                log.error("order %s failed: %s", order_id, exc)
                await query.message.reply_text(T.fulfil_error(str(exc)), parse_mode=HTML)
                return
            suffix = T.approved_by(admin.first_name or str(admin.id))
            await self._mark_decided(query.message, suffix)
            await self._close_receipts(context.bot, order_id, suffix, query.message)
        else:
            if not self.db.move_order(order_id, "rejected", ("pending",)):
                await query.answer(T.ALREADY_HANDLED, show_alert=True)
                return
            self.db.finish_order(order_id, "rejected", admin.id)
            await query.answer("رد شد")
            order = self.db.get_order(order_id)
            # an order paid from the wallet whose delivery failed: rejecting it gives the money back
            balance = self.db.refund_to_balance(order_id, admin.id)
            if balance is not None:
                text = T.wallet_refund(order_id, int(order["final_price"]), balance)
            else:
                text = T.rejected(self.cfg.support)
            try:
                await context.bot.send_message(order["tg_id"], text, parse_mode=HTML)
            except TelegramError as exc:
                log.info("could not notify user %s: %s", order["tg_id"], exc)
            suffix = T.rejected_by(admin.first_name or str(admin.id))
            await self._mark_decided(query.message, suffix)
            await self._close_receipts(context.bot, order_id, suffix, query.message)

    # ---- admin commands ----------------------------------------------------
    async def cmd_admin(self, update: Update, context: Ctx) -> None:
        help_text = T.ADMIN_HELP if self.cfg.is_admin(update.effective_user.id) else T.REVIEWER_HELP
        await update.effective_message.reply_text(help_text, parse_mode=HTML)

    async def cmd_stats(self, update: Update, context: Ctx) -> None:
        """/stats: how many customers and subscriptions, for all the staff; the money only for admins."""
        usage = None
        if self.cfg.relay_secret:
            usage = traffic.usage(self._relay_traffic_state(), self.cfg.relay_traffic_both, int(time.time()))
        text = T.stats_text(self.db.stats(), money=self.cfg.is_admin(update.effective_user.id), usage=usage)
        await update.effective_message.reply_text(text, parse_mode=HTML)

    async def cmd_pending(self, update: Update, context: Ctx) -> None:
        orders = self.db.pending_orders()
        if not orders:
            await update.effective_message.reply_text("رسید در انتظاری نیست. ✅")
            return
        for order in orders[:15]:
            await self._notify_staff(context.bot, order["id"], only=update.effective_user.id)

    async def cmd_plans(self, update: Update, context: Ctx) -> None:
        plans = self.db.list_plans(active_only=False)
        markup = inline([[(f"✏️ #{p['id']} {p['title']}", f"pe:{p['id']}")] for p in plans]) if plans else None
        await update.effective_message.reply_text(T.plans_text(plans), parse_mode=HTML, reply_markup=markup)

    @staticmethod
    def _as_ordered(plan: sqlite3.Row | None, order: sqlite3.Row) -> dict | None:
        """The plan as the customer saw it when ordering; the admin may have edited it since."""
        if plan is None:
            return None
        shown = dict(plan)
        if order["gb"] is not None:
            shown["gb"] = order["gb"]
        if order["days"] is not None:
            shown["days"] = order["days"]
        return shown

    def _plan_buttons(self, plan: sqlite3.Row) -> InlineKeyboardMarkup:
        pid = plan["id"]
        toggle = "🚫 غیرفعال کن" if plan["active"] else "✅ فعال کن"
        return inline(
            [
                [(T.PLAN_FIELD_BUTTONS["gb"], f"pef:{pid}:gb"), (T.PLAN_FIELD_BUTTONS["price"], f"pef:{pid}:price")],
                [(T.PLAN_FIELD_BUTTONS["days"], f"pef:{pid}:days"), (T.PLAN_FIELD_BUTTONS["title"], f"pef:{pid}:title")],
                [(T.PLAN_FIELD_BUTTONS["reseller_price"], f"pef:{pid}:reseller_price")],
                [(toggle, f"pet:{pid}"), ("✖️ بستن", "pex")],
            ]
        )

    async def _show_plan_editor(self, message: Message, plan: sqlite3.Row, saved: bool = False) -> None:
        text = (T.PLAN_SAVED + "\n\n" if saved else "") + T.plan_editor(plan)
        await message.reply_text(text, parse_mode=HTML, reply_markup=self._plan_buttons(plan))

    async def cmd_editplan(self, update: Update, context: Ctx) -> None:
        message = update.effective_message
        args = [en_digits(a) for a in context.args]
        if not args or not args[0].lstrip("#").isdigit() or len(args) % 2 == 0:
            await message.reply_text(T.EDITPLAN_USAGE, parse_mode=HTML)
            return
        plan = self.db.get_plan(int(args[0].lstrip("#")))
        if plan is None:
            await message.reply_text(T.PLAN_NOT_FOUND)
            return
        changes = {}
        for word, raw in zip(args[1::2], args[2::2]):
            field = T.PLAN_FIELD_WORDS.get(word.lower())
            value = parse_plan_value(field, raw) if field else None
            if value is None:
                await message.reply_text(T.EDITPLAN_USAGE, parse_mode=HTML)
                return
            changes[field] = value
        for field, value in changes.items():
            self.db.update_plan(plan["id"], field, value)
        await self._show_plan_editor(message, self.db.get_plan(plan["id"]), saved=bool(changes))

    async def _save_plan_value(self, update: Update, context: Ctx, text: str) -> None:
        plan_id, field = context.user_data.get("plan_edit", (None, None))
        plan = self.db.get_plan(plan_id) if plan_id else None
        if plan is None:
            context.user_data.pop("state", None)
            await update.message.reply_text(T.PLAN_NOT_FOUND)
            return
        value = parse_plan_value(field, text)
        if value is None:
            await update.message.reply_text(T.PLAN_BAD_VALUE)  # stay in this state so the admin can retry
            return
        self.db.update_plan(plan_id, field, value)
        context.user_data.pop("state", None)
        context.user_data.pop("plan_edit", None)
        await self._show_plan_editor(update.message, self.db.get_plan(plan_id), saved=True)

    async def _cb_plan(self, update: Update, context: Ctx, action: str, rest: str) -> None:
        query = update.callback_query
        if action == "pex":
            context.user_data.pop("state", None)
            context.user_data.pop("plan_edit", None)
            await query.answer()
            await self._edit(query, T.PLAN_EDITOR_CLOSED)
            return
        plan_id, _, field = rest.partition(":")
        plan = self.db.get_plan(int(plan_id))
        if plan is None:
            await query.answer(T.PLAN_NOT_FOUND, show_alert=True)
            return
        if action == "pe":
            await query.answer()
            await self._show_plan_editor(query.message, plan)
        elif action == "pet":
            self.db.set_plan_active(plan["id"], not plan["active"])
            plan = self.db.get_plan(plan["id"])
            await query.answer("✅ فعال شد" if plan["active"] else "🚫 غیرفعال شد")
            await self._edit(query, T.plan_editor(plan), self._plan_buttons(plan))
        elif field in T.PLAN_FIELD_BUTTONS:
            context.user_data["state"] = "planedit"
            context.user_data["plan_edit"] = (plan["id"], field)
            await query.answer()
            await query.message.reply_text(T.plan_ask(plan, field), parse_mode=HTML)
        else:
            raise ValueError(field)

    async def cmd_addplan(self, update: Update, context: Ctx) -> None:
        raw = update.effective_message.text.partition(" ")[2]
        parts = [p.strip() for p in raw.split("|")]
        try:
            title = parts[0]
            gb = float(en_digits(parts[1]))
            days = int(en_digits(parts[2]))
            price = int(en_digits(parts[3]).replace(",", "").replace("٬", ""))
            if not title or gb <= 0 or days <= 0 or price < 0:
                raise ValueError
        except (IndexError, ValueError):
            await update.effective_message.reply_text(
                "فرمت درست:\n<code>/addplan عنوان | حجم (گیگ) | مدت (روز) | قیمت (تومان)</code>", parse_mode=HTML
            )
            return
        plan_id = self.db.add_plan(title, gb, days, price)
        await update.effective_message.reply_text(f"✅ پلن #{plan_id} ساخته شد.\n\n" + T.plans_text(self.db.list_plans(False)), parse_mode=HTML)

    async def cmd_delplan(self, update: Update, context: Ctx) -> None:
        try:
            plan_id = int(en_digits(context.args[0]))
        except (IndexError, ValueError):
            await update.effective_message.reply_text("فرمت درست: /delplan شماره‌ی پلن")
            return
        done = self.db.deactivate_plan(plan_id)
        await update.effective_message.reply_text("✅ پلن غیرفعال شد." if done else "پلنی با این شماره نیست.")

    async def cmd_codes(self, update: Update, context: Ctx) -> None:
        await update.effective_message.reply_text(T.codes_text(self.db.list_codes()), parse_mode=HTML)

    async def cmd_addcode(self, update: Update, context: Ctx) -> None:
        args = [en_digits(a) for a in context.args]
        try:
            code = args[0].upper()
            percent = int(args[1])
            max_uses = int(args[2]) if len(args) > 2 else 0
            days = int(args[3]) if len(args) > 3 else 0
            if not code.isalnum() or not 1 <= percent <= 100 or max_uses < 0 or days < 0:
                raise ValueError
        except (IndexError, ValueError):
            await update.effective_message.reply_text(
                "فرمت درست:\n<code>/addcode کد درصد [تعداد استفاده] [مهلت به روز]</code>\n"
                "کد فقط حروف انگلیسی و عدد. تعداد و مهلت صفر یعنی نامحدود.",
                parse_mode=HTML,
            )
            return
        expires = int(time.time()) + days * 86400 if days else None
        if not self.db.add_code(code, percent, max_uses, expires):
            await update.effective_message.reply_text("این کد از قبل وجود داره.")
            return
        await update.effective_message.reply_text(
            f"✅ کد <code>{html.escape(code)}</code> با {fa(percent)}٪ تخفیف ساخته شد.", parse_mode=HTML
        )

    async def cmd_delcode(self, update: Update, context: Ctx) -> None:
        if not context.args:
            await update.effective_message.reply_text("فرمت درست: /delcode کد")
            return
        done = self.db.disable_code(context.args[0])
        await update.effective_message.reply_text("✅ کد غیرفعال شد." if done else "چنین کدی نیست.")

    async def cmd_user(self, update: Update, context: Ctx) -> None:
        if not context.args:
            await update.effective_message.reply_text("فرمت درست: /user آیدی‌عددی یا @یوزرنیم")
            return
        user = self.db.find_user(en_digits(context.args[0]))
        if user is None:
            await update.effective_message.reply_text("کاربری پیدا نشد.")
            return
        await self._send_user_card(context.bot, update.effective_chat.id, user)

    async def _send_user_card(self, bot: Bot, chat_id: int, user: sqlite3.Row) -> None:
        """A user's subscriptions with live status, recent orders, and buttons for staff."""
        services = self.db.user_services(user["tg_id"])
        shown = services[-10:]
        statuses = await asyncio.gather(*(self.shop.status(s) for s in shown), return_exceptions=True)
        blocks, rows = [], []
        for number, (service, status) in enumerate(zip(shown, statuses), 1):
            plan = self.db.get_plan(service["plan_id"]) if service["plan_id"] else None
            if isinstance(status, BaseException):
                log.info("status of %s failed: %s", service["email"], status)
                status = None
            blocks.append((number, T.plan_title(plan, service), status, service["email"]))
            row = [(f"🔗 لینک {fa(number)}", f"slink:{service['id']}")]
            if not service["is_trial"]:
                row.append((f"🔄 تمدید دستی {fa(number)}", f"mren:{service['id']}"))
            rows.append(row)
        rows.append([("🎁 اشتراک دستی جدید", f"give:{user['tg_id']}")])
        text = T.user_info(user, blocks, self.db.user_orders(user["tg_id"]), hidden=len(services) - len(shown))
        await bot.send_message(chat_id, text, parse_mode=HTML, reply_markup=inline(rows))

    # ---- subscriptions made or renewed by hand (admins and reviewers) ---------
    async def cmd_give(self, update: Update, context: Ctx) -> None:
        message = update.effective_message
        args = [en_digits(a) for a in context.args]
        if not args or len(args) > 3:
            await message.reply_text(T.GIVE_USAGE, parse_mode=HTML)
            return
        customer = self.db.find_user(args[0])
        if customer is None:
            await message.reply_text(T.GIVE_NO_USER)
            return
        if len(args) == 1:
            await self._send_give_choices(context.bot, message.chat_id, customer)
            return
        try:
            if len(args) == 2:
                plan = self.db.get_plan(int(args[1]))
                if plan is None or not plan["active"]:
                    await message.reply_text(T.PLAN_GONE)
                    return
                title, gb, days = plan["title"], float(plan["gb"]), int(plan["days"])
                data = f"giveok:{customer['tg_id']}:{plan['id']}"
            else:
                gb, days = float(args[1]), int(args[2])
                if not (0 < gb <= 10000 and 1 <= days <= 3650):
                    await message.reply_text(T.GIVE_BAD_SIZE)
                    return
                title, data = T.custom_title(gb), f"giveok:{customer['tg_id']}:{gb:g}:{days}"
        except ValueError:
            await message.reply_text(T.GIVE_USAGE, parse_mode=HTML)
            return
        await message.reply_text(
            T.give_confirm(T.person(customer), title, gb, days),
            parse_mode=HTML,
            reply_markup=inline([[("✅ بساز", data), CANCEL_BUTTON]]),
        )

    async def _send_give_choices(self, bot: Bot, chat_id: int, customer: sqlite3.Row) -> None:
        plans = self.db.list_plans()
        if not plans:
            await bot.send_message(chat_id, T.NO_PLANS)
            return
        rows = [[(T.plan_button(p), f"givep:{customer['tg_id']}:{p['id']}")] for p in plans] + [[CANCEL_BUTTON]]
        await bot.send_message(chat_id, T.give_choose(T.person(customer)), reply_markup=inline(rows))

    @staticmethod
    def _who(user) -> str:
        handle = f"@{user.username}" if user.username else str(user.id)
        return f"{user.first_name or user.id} ({handle})"

    async def _edit(self, query, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
        try:
            await query.message.edit_text(text, parse_mode=HTML, reply_markup=markup, disable_web_page_preview=True)
        except BadRequest:
            await query.message.reply_text(text, parse_mode=HTML, reply_markup=markup, disable_web_page_preview=True)

    def _claim(self, query) -> bool:
        """True the first time a confirmation message is acted on: a double tap must not give twice."""
        key = (query.message.chat_id, query.message.message_id)
        if key in self._done:
            return False
        if len(self._done) > 10000:
            self._done.clear()
        self._done.add(key)
        return True

    async def _send_to_customer(self, bot: Bot, service: sqlite3.Row, text: str) -> bool:
        try:
            await self._send_link(bot, service["tg_id"], service, text)
        except Forbidden:
            self.db.mark_blocked(service["tg_id"])
            return False
        except TelegramError as exc:
            log.warning("could not send a subscription to %s: %s", service["tg_id"], exc)
            return False
        return True

    async def _tell_staff(self, bot: Bot, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
        """Admins and reviewers: things to act on, like a payment to sort out or a blocked server."""
        for chat_id in sorted(self.cfg.admin_ids | self.cfg.reviewer_ids):
            try:
                await bot.send_message(chat_id, text, parse_mode=HTML, disable_web_page_preview=True, reply_markup=markup)
            except TelegramError as exc:
                log.info("could not message staff member %s: %s", chat_id, exc)

    def _setting_json(self, key: str) -> object:
        row = self.db.get_setting(key)
        try:
            return json.loads(row["value"]) if row is not None else None
        except ValueError:
            return None

    async def _tell_admins(self, bot: Bot, text: str, actor_id: int) -> None:
        for admin in sorted(self.cfg.admin_ids - {actor_id}):
            try:
                await bot.send_message(admin, text, parse_mode=HTML, disable_web_page_preview=True)
            except TelegramError as exc:
                log.info("could not notify admin %s: %s", admin, exc)

    async def _cb_staff(self, update: Update, context: Ctx, action: str, rest: str) -> None:
        query = update.callback_query
        bot = context.bot
        staff = query.from_user
        if action == "staffx":
            await query.answer()
            await self._edit(query, T.STAFF_CANCELLED)
            return

        if action == "slink":
            service = self.db.get_service(int(rest))
            if service is None:
                await query.answer(T.INVALID, show_alert=True)
                return
            await query.answer()
            link = html.escape(self.shop.sub_link(service))
            await bot.send_message(query.message.chat_id, f"🔗 <code>{link}</code>", parse_mode=HTML)
            return

        if action in ("give", "givep", "giveok"):
            uid, *details = rest.split(":")
            customer = self.db.get_user(int(uid))
            if customer is None:
                await query.answer(T.INVALID, show_alert=True)
                return
            if action == "give":
                await query.answer()
                await self._send_give_choices(bot, query.message.chat_id, customer)
                return
            plan = None
            if len(details) == 1:  # one of the plans
                plan = self.db.get_plan(int(details[0]))
                if plan is None or not plan["active"]:
                    await query.answer(T.PLAN_GONE, show_alert=True)
                    return
                title, gb, days = plan["title"], float(plan["gb"]), int(plan["days"])
            elif len(details) == 2 and action == "giveok":  # a custom size and length
                gb, days = float(details[0]), int(details[1])
                if not (0 < gb <= 10000 and 1 <= days <= 3650):
                    raise ValueError("bad size")
                title = T.custom_title(gb)
            else:
                raise ValueError(rest)
            if action == "givep":
                await query.answer()
                markup = inline([[("✅ بساز", f"giveok:{uid}:{plan['id']}"), CANCEL_BUTTON]])
                await self._edit(query, T.give_confirm(T.person(customer), title, gb, days), markup)
                return
            if not self._claim(query):
                await query.answer(T.STAFF_DONE_ALREADY, show_alert=True)
                return
            await query.answer(T.WORKING)
            try:
                service = await self.shop.give(customer["tg_id"], gb, days, plan["id"] if plan else None, staff.id)
            except (ShopError, PanelError) as exc:
                log.error("manual subscription for %s failed: %s", customer["tg_id"], exc)
                self._done.discard((query.message.chat_id, query.message.message_id))
                await query.message.reply_text(T.manual_error(str(exc)), parse_mode=HTML)
                return
            link = self.shop.sub_link(service)
            text = T.manual_ready(title, gb, days, link, self.cfg.ip_limit)
            delivered = await self._send_to_customer(bot, service, text)
            await self._edit(query, T.staff_done(link, delivered))
            await self._tell_admins(bot, T.audit_give(self._who(staff), T.person(customer), title, gb, days), staff.id)
            return

        # mren / mrenp / mrenok: renew one subscription by hand
        sid, *details = rest.split(":")
        service = self.db.get_service(int(sid))
        if service is None or not service["active"] or service["is_trial"]:
            await query.answer(T.INVALID, show_alert=True)
            return
        customer = self.db.get_user(service["tg_id"])
        current = self.db.get_plan(service["plan_id"]) if service["plan_id"] else None
        title = T.plan_title(current, service)
        who = T.person(customer) if customer is not None else str(service["tg_id"])
        if action == "mren":
            plans = self.db.list_plans()
            if not plans:
                await query.answer(T.NO_PLANS, show_alert=True)
                return
            await query.answer()
            rows = [[(T.plan_button(p), f"mrenp:{sid}:{p['id']}")] for p in plans] + [[CANCEL_BUTTON]]
            await bot.send_message(query.message.chat_id, T.renew_choose(who, title), reply_markup=inline(rows))
            return
        plan = self.db.get_plan(int(details[0])) if len(details) == 1 else None
        if plan is None or not plan["active"]:
            await query.answer(T.PLAN_GONE, show_alert=True)
            return
        if action == "mrenp":
            await query.answer()
            markup = inline([[("✅ تمدید کن", f"mrenok:{sid}:{plan['id']}"), CANCEL_BUTTON]])
            await self._edit(query, T.renew_confirm(who, title, plan), markup)
            return
        if not self._claim(query):
            await query.answer(T.STAFF_DONE_ALREADY, show_alert=True)
            return
        await query.answer(T.WORKING)
        try:
            await self.shop.renew_by_hand(service, plan, staff.id)
        except (ShopError, PanelError) as exc:
            log.error("manual renewal of %s failed: %s", service["email"], exc)
            self._done.discard((query.message.chat_id, query.message.message_id))
            await query.message.reply_text(T.manual_error(str(exc)), parse_mode=HTML)
            return
        link = self.shop.sub_link(service)
        text = T.service_ready(plan, link, renewed=True, devices=self.cfg.ip_limit)
        delivered = await self._send_to_customer(bot, service, text)
        await self._edit(query, T.staff_done(link, delivered))
        await self._tell_admins(bot, T.audit_renew(self._who(staff), who, plan), staff.id)

    # ---- resellers -----------------------------------------------------------
    # A reseller (added by an admin with /addreseller) makes subscriptions for customers of their own, paid
    # from their wallet at the plans' reseller prices, and renews, pauses or deletes them. Every button is
    # "rs:<what>[:<args>]", and every one is checked against the reseller who pressed it.
    def _rs_service(self, service_id: int, reseller_id: int) -> sqlite3.Row | None:
        service = self.db.get_service(service_id)
        if service is None or not service["active"] or service["reseller_id"] != reseller_id:
            return None
        return service

    def _rs_home_markup(self) -> InlineKeyboardMarkup:
        rows = [[(T.BTN_RS_NEW, "rs:new"), (T.BTN_RS_LIST, "rs:list:0")], [(T.BTN_RS_FIND, "rs:find")]]
        if self.cfg.wallet_enabled:
            rows[1].append((T.BTN_RS_TOPUP, "rs:topup"))
        return inline(rows)

    async def reseller_panel(self, update: Update, context: Ctx) -> None:
        user_id = update.effective_user.id
        text = T.reseller_panel(self.db.balance(user_id), self.db.reseller_stats(user_id))
        await update.effective_message.reply_text(text, parse_mode=HTML, reply_markup=self._rs_home_markup())

    async def _rs_send_plans(self, bot: Bot, chat_id: int, service: sqlite3.Row | None = None) -> None:
        plans = self.db.reseller_plans()
        if not plans:
            await bot.send_message(chat_id, T.RS_NO_PLANS)
            return
        if service is None:
            rows = [[(T.reseller_plan_button(p), f"rs:np:{p['id']}")] for p in plans]
            text = T.reseller_choose_plan()
        else:
            rows = [[(T.reseller_plan_button(p), f"rs:rp:{service['id']}:{p['id']}")] for p in plans]
            text = T.reseller_choose_plan(service["customer"] or "—")
        await bot.send_message(chat_id, text, parse_mode=HTML, reply_markup=inline(rows + [[("❌ انصراف", "rs:x")]]))

    async def _rs_name(self, update: Update, context: Ctx, text: str) -> None:
        """The customer's name, typed after choosing a plan for a new subscription."""
        user_id = update.effective_user.id
        name = " ".join(text.split())
        plan = self.db.get_plan(context.user_data.get("rs_plan") or 0)
        if plan is None or plan["reseller_price"] is None or not plan["active"]:
            context.user_data.pop("state", None)
            await update.message.reply_text(T.PLAN_GONE)
            return
        if not 0 < len(name) <= T.RESELLER_NAME_MAX:
            await update.message.reply_text(T.RS_BAD_NAME)  # still waiting for a name
            return
        context.user_data.pop("state", None)
        context.user_data["rs_customer"] = name
        balance = self.db.balance(user_id)
        if balance >= int(plan["reseller_price"]):
            rows = [[("✅ بساز", f"rs:ok:{plan['id']}"), ("❌ انصراف", "rs:x")]]
        else:
            rows = [[(T.BTN_RS_TOPUP, "rs:topup")]] if self.cfg.wallet_enabled else []
            rows.append([("❌ انصراف", "rs:x")])
        await update.message.reply_text(T.reseller_confirm(name, plan, balance), parse_mode=HTML, reply_markup=inline(rows))

    async def _rs_send_list(self, bot: Bot, chat_id: int, page: int, query: str = "") -> None:
        reseller_id = chat_id
        total = self.db.reseller_service_count(reseller_id)
        if total == 0:
            await bot.send_message(chat_id, T.RS_NONE)
            return
        page = max(0, page)
        services = self.db.reseller_services(reseller_id, page * T.RESELLER_PAGE, T.RESELLER_PAGE, query)
        if query and not services:
            await bot.send_message(chat_id, T.RS_NO_MATCH)
            return
        rows = [[(f"👤 {s['customer'] or '—'}", f"rs:s:{s['id']}")] for s in services]
        if not query:
            nav = []
            if page > 0:
                nav.append(("◀️ قبلی", f"rs:list:{page - 1}"))
            if (page + 1) * T.RESELLER_PAGE < total:
                nav.append(("بعدی ▶️", f"rs:list:{page + 1}"))
            if nav:
                rows.append(nav)
        await bot.send_message(chat_id, T.reseller_list(services, total, page, query), parse_mode=HTML, reply_markup=inline(rows))

    async def _rs_send_card(self, bot: Bot, chat_id: int, service: sqlite3.Row) -> None:
        plan = self.db.get_plan(service["plan_id"]) if service["plan_id"] else None
        try:
            status = await self.shop.status(service)
        except PanelError as exc:
            log.info("status of %s failed: %s", service["email"], exc)
            status = None
        sid = service["id"]
        pause = ("▶️ فعال کن", f"rs:on:{sid}") if status is not None and not status.enabled else ("⏸ غیرفعال کن", f"rs:off:{sid}")
        rows = [
            [("🔗 لینک و QR", f"rs:link:{sid}"), ("🔄 تمدید", f"rs:ren:{sid}")],
            [pause, ("🗑 حذف", f"rs:del:{sid}")],
            [(T.BTN_RS_LIST, "rs:list:0")],
        ]
        text = T.reseller_service(service, T.plan_title(plan, service), status)
        await bot.send_message(chat_id, text, parse_mode=HTML, reply_markup=inline(rows))

    async def _rs_send_link(self, bot: Bot, chat_id: int, service: sqlite3.Row, text: str) -> None:
        """The link and QR code, for the reseller to pass on (no Mini App button: that one is theirs)."""
        await bot.send_message(chat_id, text, parse_mode=HTML, disable_web_page_preview=True)
        try:
            await bot.send_photo(chat_id, qr_png(self.shop.sub_link(service)), caption=T.QR_CAPTION)
        except Exception:
            log.exception("could not send QR code")

    async def _cb_reseller(self, update: Update, context: Ctx, rest: str) -> None:
        query = update.callback_query
        bot = context.bot
        uid = query.from_user.id
        what, *args = rest.split(":")
        if what == "x":
            for key in ("state", "rs_plan", "rs_customer"):
                context.user_data.pop(key, None)
            await query.answer()
            await self._edit(query, T.CANCELLED)
            return
        if what == "topup":
            await query.answer()
            await self.wallet(update, context)
            return
        if what == "new":
            await query.answer()
            await self._rs_send_plans(bot, uid)
            return
        if what == "np":
            plan = self.db.get_plan(int(args[0]))
            if plan is None or plan["reseller_price"] is None or not plan["active"]:
                await query.answer(T.PLAN_GONE, show_alert=True)
                return
            context.user_data["state"] = "rs_name"
            context.user_data["rs_plan"] = plan["id"]
            await query.answer()
            await query.message.reply_text(T.RS_ASK_NAME, parse_mode=HTML)
            return
        if what == "ok":
            await self._rs_create(query, context, int(args[0]))
            return
        if what == "list":
            await query.answer()
            await self._rs_send_list(bot, uid, int(args[0]))
            return
        if what == "find":
            context.user_data["state"] = "rs_find"
            await query.answer()
            await query.message.reply_text(T.RS_ASK_FIND)
            return

        # the rest act on one subscription of the reseller's
        service = self._rs_service(int(args[0]), uid)
        if service is None:
            await query.answer(T.RS_NOT_FOUND, show_alert=True)
            return
        customer = service["customer"] or "—"
        if what == "s":
            await query.answer()
            await self._rs_send_card(bot, uid, service)
        elif what == "link":
            await query.answer()
            text = f"👤 <b>{html.escape(customer)}</b>\n🔗 لینک اشتراک (برای کپی روش بزن):\n<code>{html.escape(self.shop.sub_link(service))}</code>"
            await self._rs_send_link(bot, uid, service, text)
        elif what == "ren":
            await query.answer()
            await self._rs_send_plans(bot, uid, service)
        elif what == "rp":
            plan = self.db.get_plan(int(args[1]))
            if plan is None or plan["reseller_price"] is None or not plan["active"]:
                await query.answer(T.PLAN_GONE, show_alert=True)
                return
            balance = self.db.balance(uid)
            await query.answer()
            if balance >= int(plan["reseller_price"]):
                rows = [[("✅ تمدید کن", f"rs:rok:{service['id']}:{plan['id']}"), ("❌ انصراف", "rs:x")]]
            else:
                rows = ([[(T.BTN_RS_TOPUP, "rs:topup")]] if self.cfg.wallet_enabled else []) + [[("❌ انصراف", "rs:x")]]
            await self._edit(query, T.reseller_confirm(customer, plan, balance, renew=True), inline(rows))
        elif what == "rok":
            await self._rs_renew(query, context, service, int(args[1]))
        elif what in ("on", "off"):
            await query.answer(T.WORKING)
            try:
                await self.shop.set_enabled(service, what == "on")
            except PanelError as exc:
                log.error("reseller %s could not %s %s: %s", uid, what, service["email"], exc)
                await query.message.reply_text(T.TEMP_ERROR)
                return
            await query.message.reply_text(T.RS_RESUMED if what == "on" else T.RS_PAUSED)
            await self._rs_send_card(bot, uid, service)
        elif what == "del":
            try:
                refund = await self.shop.resale_refund(service)
            except PanelError as exc:
                log.error("refund of %s could not be worked out: %s", service["email"], exc)
                await query.answer(T.TEMP_ERROR, show_alert=True)
                return
            await query.answer()
            rows = [[("🗑 آره، حذف کن", f"rs:dok:{service['id']}"), ("❌ انصراف", "rs:x")]]
            await bot.send_message(uid, T.reseller_delete_confirm(customer, refund), parse_mode=HTML, reply_markup=inline(rows))
        elif what == "dok":
            if not self._claim(query):
                await query.answer(T.STAFF_DONE_ALREADY, show_alert=True)
                return
            await query.answer(T.WORKING)
            try:
                refund, balance = await self.shop.delete_resale(uid, service)
            except (ShopError, PanelError) as exc:
                (log.error if isinstance(exc, PanelError) else log.info)("reseller %s could not delete %s: %s", uid, service["email"], exc)
                self._done.discard((query.message.chat_id, query.message.message_id))
                await query.message.reply_text(str(exc) if isinstance(exc, ShopError) else T.TEMP_ERROR)
                return
            await self._edit(query, T.reseller_deleted(customer, refund, balance))
        else:
            raise ValueError(what)

    async def _rs_create(self, query, context: Ctx, plan_id: int) -> None:
        uid = query.from_user.id
        customer = context.user_data.get("rs_customer")
        if not customer or context.user_data.get("rs_plan") != plan_id:
            await query.answer(T.RS_EXPIRED, show_alert=True)
            return
        plan = self.db.get_plan(plan_id)
        if plan is None:
            await query.answer(T.PLAN_GONE, show_alert=True)
            return
        if not self._claim(query):
            await query.answer(T.STAFF_DONE_ALREADY, show_alert=True)
            return
        await query.answer(T.WORKING)
        try:
            service = await self.shop.resell(uid, plan, customer)
        except (ShopError, PanelError) as exc:
            (log.error if isinstance(exc, PanelError) else log.info)("reseller %s could not make a subscription: %s", uid, exc)
            self._done.discard((query.message.chat_id, query.message.message_id))
            await query.message.reply_text(T.reseller_error(str(exc) if isinstance(exc, ShopError) else T.TEMP_ERROR), parse_mode=HTML)
            return
        context.user_data.pop("rs_plan", None)
        context.user_data.pop("rs_customer", None)
        await self._edit(query, T.RS_CREATED)
        text = T.reseller_ready(customer, plan, self.shop.sub_link(service), self.db.balance(uid), devices=self.cfg.ip_limit)
        await self._rs_send_link(context.bot, uid, service, text)

    async def _rs_renew(self, query, context: Ctx, service: sqlite3.Row, plan_id: int) -> None:
        uid = query.from_user.id
        plan = self.db.get_plan(plan_id)
        if plan is None:
            await query.answer(T.PLAN_GONE, show_alert=True)
            return
        if not self._claim(query):
            await query.answer(T.STAFF_DONE_ALREADY, show_alert=True)
            return
        await query.answer(T.WORKING)
        try:
            await self.shop.resell_renew(uid, service, plan)
        except (ShopError, PanelError) as exc:
            (log.error if isinstance(exc, PanelError) else log.info)("reseller %s could not renew %s: %s", uid, service["email"], exc)
            self._done.discard((query.message.chat_id, query.message.message_id))
            await query.message.reply_text(T.reseller_error(str(exc) if isinstance(exc, ShopError) else T.TEMP_ERROR), parse_mode=HTML)
            return
        text = T.reseller_ready(
            service["customer"] or "—", plan, self.shop.sub_link(service), self.db.balance(uid), renewed=True,
            devices=self.cfg.ip_limit,
        )
        await self._edit(query, text)

    # ---- becoming a reseller: users ask, admins decide --------------------------
    async def reseller_apply(self, update: Update, context: Ctx) -> None:
        user_id = update.effective_user.id
        message = update.effective_message
        if self.db.is_reseller(user_id):
            await self.reseller_panel(update, context)
            return
        if not self.cfg.reseller_signup:
            await message.reply_text(T.RS_APPLY_OFF)
            return
        if self.db.pending_reseller_request(user_id) is not None:
            await message.reply_text(T.RS_APPLY_PENDING)
            return
        waited = int(time.time()) - self.db.last_rejection(user_id)
        if waited < T.RS_APPLY_WAIT_DAYS * 86400:
            await message.reply_text(T.rs_apply_wait(max(1, T.RS_APPLY_WAIT_DAYS - waited // 86400)))
            return
        context.user_data["state"] = "rs_apply"
        await message.reply_text(T.RS_APPLY_ASK, parse_mode=HTML)

    async def _rs_apply_note(self, update: Update, context: Ctx, text: str) -> None:
        """What the user wrote about themselves: the request goes to the admins."""
        user_id = update.effective_user.id
        note = text.strip()
        if not 3 <= len(note) <= T.RS_APPLY_NOTE_MAX:
            await update.message.reply_text(T.RS_APPLY_BAD)  # still waiting
            return
        context.user_data.pop("state", None)
        request_id = self.db.add_reseller_request(user_id, note)
        if request_id is None:
            await update.message.reply_text(T.RS_APPLY_PENDING)
            return
        await update.message.reply_text(T.RS_APPLY_SENT, reply_markup=self.main_menu(user_id))
        for admin in sorted(self.cfg.admin_ids):
            await self._send_reseller_request(context.bot, admin, self.db.get_reseller_request(request_id))

    async def _send_reseller_request(self, bot: Bot, chat_id: int, request: sqlite3.Row) -> None:
        markup = inline([[("✅ تأیید", f"rsa:ok:{request['id']}"), ("❌ رد", f"rsa:no:{request['id']}")]])
        try:
            await bot.send_message(
                chat_id, T.reseller_request(request, self.db.get_user(request["tg_id"])), parse_mode=HTML, reply_markup=markup
            )
        except TelegramError as exc:
            log.info("could not send reseller request %s to %s: %s", request["id"], chat_id, exc)

    async def cmd_requests(self, update: Update, context: Ctx) -> None:
        requests = self.db.pending_reseller_requests()
        if not requests:
            await update.effective_message.reply_text("درخواست نمایندگی در انتظاری نیست. ✅")
            return
        for request in requests[:15]:
            await self._send_reseller_request(context.bot, update.effective_chat.id, request)

    async def _cb_reseller_request(self, update: Update, context: Ctx, rest: str) -> None:
        query = update.callback_query
        admin = query.from_user
        what, request_id = rest.split(":")
        if what not in ("ok", "no"):
            raise ValueError(what)
        approve = what == "ok"
        if not self.db.decide_reseller_request(int(request_id), approve, admin.id):
            await query.answer(T.RS_APPLY_DONE, show_alert=True)
            return
        await query.answer("✅" if approve else "❌")
        request = self.db.get_reseller_request(int(request_id))
        user = self.db.get_user(request["tg_id"])
        by = admin.first_name or str(admin.id)
        text = T.reseller_request(request, user)
        await self._edit(query, T.reseller_request_decided(text, approve, by))
        await self._tell_admins(context.bot, T.reseller_request_decided(text, approve, by), admin.id)
        tg_id = request["tg_id"]
        try:
            if approve:
                await context.bot.send_message(
                    tg_id, T.reseller_welcome(self.cfg.brand), parse_mode=HTML, reply_markup=self.main_menu(tg_id)
                )
            else:
                await context.bot.send_message(tg_id, T.RS_APPLY_REJECTED, reply_markup=self.main_menu(tg_id))
        except Forbidden:
            self.db.mark_blocked(tg_id)
        except TelegramError as exc:
            log.info("could not tell %s about their reseller request: %s", tg_id, exc)
        if approve:
            await self._set_reseller_menu(context.bot, tg_id, on=True)

    # ---- resellers: admin commands -------------------------------------------
    async def cmd_resellers(self, update: Update, context: Ctx) -> None:
        text = T.resellers_text(self.db.list_resellers(), self.cfg.reseller_refund)
        await update.effective_message.reply_text(text, parse_mode=HTML)

    async def _set_reseller_menu(self, bot: Bot, tg_id: int, on: bool) -> None:
        if self.cfg.is_staff(tg_id):
            return  # staff keep their own menu
        try:
            if on:
                menu = self._commands(T.RESELLER_COMMANDS + self._user_menu())
                await bot.set_my_commands(menu, scope=BotCommandScopeChat(tg_id))
            else:
                await bot.delete_my_commands(scope=BotCommandScopeChat(tg_id))
        except TelegramError as exc:
            log.info("could not set the commands of %s: %s", tg_id, exc)

    async def cmd_addreseller(self, update: Update, context: Ctx) -> None:
        message = update.effective_message
        if not context.args:
            await message.reply_text(T.RESELLERS_USAGE, parse_mode=HTML)
            return
        user = self.db.find_user(en_digits(context.args[0]))
        if user is None:
            await message.reply_text(T.WALLET_NO_USER)
            return
        note = " ".join(context.args[1:])[:100] or None
        self.db.add_reseller(user["tg_id"], note, update.effective_user.id)
        await message.reply_text(T.reseller_added(user), parse_mode=HTML)
        try:
            await context.bot.send_message(
                user["tg_id"], T.reseller_welcome(self.cfg.brand), parse_mode=HTML, reply_markup=self.main_menu(user["tg_id"])
            )
        except Forbidden:
            self.db.mark_blocked(user["tg_id"])
        except TelegramError as exc:
            log.info("could not tell %s they are a reseller: %s", user["tg_id"], exc)
        await self._set_reseller_menu(context.bot, user["tg_id"], on=True)

    async def cmd_delreseller(self, update: Update, context: Ctx) -> None:
        message = update.effective_message
        if not context.args:
            await message.reply_text(T.RESELLERS_USAGE, parse_mode=HTML)
            return
        user = self.db.find_user(en_digits(context.args[0]))
        if user is None or not self.db.remove_reseller(user["tg_id"]):
            await message.reply_text("این کاربر نماینده نیست.")
            return
        await message.reply_text(f"✅ پنل نمایندگی {html.escape(T.person(user))} گرفته شد. اشتراک‌هایی که ساخته کار می‌کنن.")
        try:
            await context.bot.send_message(user["tg_id"], T.RS_STOPPED, reply_markup=self.main_menu(user["tg_id"]))
        except TelegramError as exc:
            log.info("could not tell %s they are no longer a reseller: %s", user["tg_id"], exc)
        await self._set_reseller_menu(context.bot, user["tg_id"], on=False)

    async def cmd_adlink(self, update: Update, context: Ctx) -> None:
        name = (context.args[0] if context.args else "").lower()
        if not AD_LINK.fullmatch(f"ad_{name}"):
            await update.effective_message.reply_text(T.ADLINK_USAGE, parse_mode=HTML)
            return
        link = f"https://t.me/{context.bot.username}?start=ad_{name}"
        await update.effective_message.reply_text(T.adlink(name, link), parse_mode=HTML, disable_web_page_preview=True)

    async def cmd_ads(self, update: Update, context: Ctx) -> None:
        days = 0
        if context.args:
            try:
                days = int(en_digits(context.args[0]))
            except ValueError:
                days = -1
            if days <= 0:
                await update.effective_message.reply_text(T.ADS_USAGE, parse_mode=HTML)
                return
        since = int(time.time()) - days * 86400 if days else 0
        await update.effective_message.reply_text(T.ads_report(self.db.source_report(since), days), parse_mode=HTML)

    async def cmd_applylimit(self, update: Update, context: Ctx) -> None:
        """/applylimit: give the subscriptions made before IP_LIMIT was set that limit; with IP_LIMIT=0,
        take the limit off all of them."""
        if self.cfg.ip_limit <= 0:
            await update.effective_message.reply_text("⏳ در حال برداشتن محدودیت دستگاه از اشتراک‌ها…")
        else:
            await update.effective_message.reply_text(f"⏳ در حال اعمال محدودیت {fa(self.cfg.ip_limit)} دستگاه…")
        context.application.create_task(self._run_apply_limit(context.bot, update.effective_chat.id))

    async def _run_apply_limit(self, bot: Bot, chat_id: int) -> None:
        if self.cfg.ip_limit <= 0:
            text = T.limit_cleared(*await self.shop.clear_ip_limit())
        else:
            changed, kept, failed = await self.shop.apply_ip_limit()
            text = T.limit_applied(self.cfg.ip_limit, changed, kept, failed)
        await bot.send_message(chat_id, text, parse_mode=HTML)

    async def _warn_limit_behind_relay(self, bot: Bot) -> None:
        """A device limit counts IP addresses, and behind a relay every customer has the relay's: the panel
        sees one customer on "too many devices" and Fail2ban bans the relay, cutting everybody off."""
        if self.cfg.relay_secret and self.cfg.ip_limit > 0:
            log.warning("IP_LIMIT is set, but customers come through a relay: set IP_LIMIT=0 and send /applylimit")
            await self._tell_admins(bot, T.LIMIT_BEHIND_RELAY, actor_id=0)

    async def cmd_inbounds(self, update: Update, context: Ctx) -> None:
        try:
            inbounds = await self.panel.list_inbounds()
        except PanelError as exc:
            await update.effective_message.reply_text(f"⚠️ اتصال به پنل ناموفق بود:\n{html.escape(str(exc))}", parse_mode=HTML)
            return
        lines = ["🔌 <b>ورودی‌های پنل</b> (شماره | اسم | پورت)", ""]
        for inbound in inbounds:
            state = "" if inbound.get("enable", True) else " (خاموش)"
            lines.append(
                f"<code>{inbound.get('id')}</code> | {html.escape(str(inbound.get('remark', '')))} | {inbound.get('port')}{state}"
            )
        lines += ["", "شماره‌ی ورودی‌هایی که کاربرهای جدید باید بهشون وصل بشن رو با کاما توی INBOUND_IDS بنویس."]
        await update.effective_message.reply_text("\n".join(lines), parse_mode=HTML)

    # ---- broadcast ---------------------------------------------------------
    async def cmd_broadcast(self, update: Update, context: Ctx) -> None:
        context.user_data["state"] = "broadcast"
        await update.effective_message.reply_text(T.BROADCAST_ASK)

    async def _broadcast_preview(self, update: Update, context: Ctx) -> None:
        message = update.effective_message
        context.user_data["state"] = None
        context.user_data["broadcast"] = (message.chat_id, message.message_id)
        count = len(self.db.all_user_ids())
        await message.reply_text(
            f"این پیام برای {fa(count)} کاربر فرستاده می‌شه. بفرستم؟",
            reply_markup=inline([[("✅ بفرست", "bc:send"), ("❌ لغو", "bc:cancel")]]),
        )

    async def _cb_broadcast(self, update: Update, context: Ctx, what: str) -> None:
        query = update.callback_query
        source = context.user_data.pop("broadcast", None)
        if what != "send" or source is None:
            await query.answer()
            await query.message.edit_text(T.BROADCAST_CANCELLED)
            return
        await query.answer("ارسال شروع شد")
        await query.message.edit_text("📢 در حال ارسال…")
        context.application.create_task(self._run_broadcast(context, query.message.chat_id, source))

    async def _run_broadcast(self, context: Ctx, report_chat: int, source: tuple[int, int]) -> None:
        from_chat, message_id = source
        sent = failed = 0
        for user_id in self.db.all_user_ids():
            for _ in range(2):
                try:
                    await context.bot.copy_message(user_id, from_chat, message_id)
                    sent += 1
                    break
                except RetryAfter as exc:
                    await asyncio.sleep(float(exc.retry_after) + 1)
                except Forbidden:
                    self.db.mark_blocked(user_id)
                    failed += 1
                    break
                except TelegramError:
                    failed += 1
                    break
            await asyncio.sleep(0.05)
        await context.bot.send_message(report_chat, f"📢 ارسال تموم شد: {fa(sent)} موفق، {fa(failed)} ناموفق.")

    # ---- database backup ---------------------------------------------------
    async def _backup_loop(self, app: Application) -> None:
        await asyncio.sleep(300)
        while True:
            try:
                await self._send_backup(app)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("backup failed")
            await asyncio.sleep(self.cfg.backup_hours * 3600)

    async def _send_backup(self, app: Application) -> None:
        data = self.db.dump_bytes()
        name = time.strftime("salesbot-%Y%m%d-%H%M.db")
        for admin in self.cfg.admin_ids:
            try:
                await app.bot.send_document(admin, document=data, filename=name, caption=T.BACKUP_CAPTION)
            except TelegramError as exc:
                log.warning("backup to admin %s failed: %s", admin, exc)

    # ---- renewal reminders -------------------------------------------------
    async def _reminder_loop(self, app: Application) -> None:
        await asyncio.sleep(60)
        while True:
            try:
                await self._send_reminders(app)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("reminder run failed")
            await asyncio.sleep(max(1, self.cfg.reminder_hours) * 3600)

    async def _send_reminders(self, app: Application) -> None:
        for service in self.db.active_services():
            if service["is_trial"] or service["reseller_id"] is not None:
                continue  # trials have their own follow-up; resellers look after their customers themselves
            try:
                status = await self.shop.status(service)
            except PanelError as exc:
                log.info("reminder: status of %s failed: %s", service["email"], exc)
                continue
            reason = reminder_reason(status, int(service["reminded_at"]), int(time.time()))
            if reason is None:
                continue
            offer = self.shop.renewal_offer(service["tg_id"])
            text = T.reminder(reason, status) + (T.renewal_offer(offer) if offer is not None else "")
            try:
                await app.bot.send_message(
                    service["tg_id"],
                    text,
                    parse_mode=HTML,
                    reply_markup=inline([[(T.renew_button(offer), f"svc:{service['id']}:renew")]]),
                )
            except Forbidden:
                self.db.mark_blocked(service["tg_id"])
            except TelegramError as exc:
                log.info("reminder to %s failed: %s", service["tg_id"], exc)
            self.db.set_reminded(service["id"])
            await asyncio.sleep(0.1)

    # ---- follow-ups: ending trials and unfinished orders --------------------
    async def _followup_loop(self, app: Application) -> None:
        await asyncio.sleep(90)
        while True:
            for job in (self._follow_up_trials, self._remind_orders):
                try:
                    await job(app.bot)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception("follow-up run failed")
            await asyncio.sleep(FOLLOWUP_EVERY)

    async def _follow_up_trials(self, bot: Bot) -> None:
        """Offer the first-purchase discount (/trialoffer) to customers whose free trial is ending or over.

        It goes out a little before the end where it can: once the trial stops, a customer in Iran may
        not reach Telegram to see it. Each trial is followed up once."""
        percent, _ = self.shop.trial_offer()
        plans = self.db.list_plans()
        if percent <= 0 or not plans:
            return
        now = int(time.time())
        for service in self.db.trials_to_follow_up(now - TRIAL_FOLLOWUP_DAYS * 86400):
            user_id = service["tg_id"]
            try:
                status = await self.shop.status(service)
            except PanelError as exc:
                log.info("trial follow-up: status of %s failed: %s", service["email"], exc)
                continue
            reason = trial_followup_reason(status, now * 1000)
            if reason is None:
                continue
            if self.db.is_customer(user_id):
                self.db.set_reminded(service["id"])  # bought already, or was given a subscription
                continue
            if self.db.paying_since(user_id, now - PAYING_HOURS * 3600):
                continue  # looked at later: the full price may be on its way right now
            if status.used <= 0:
                text, markup = T.trial_unused(reason), None
            else:
                code = self.shop.welcome_offer(user_id)
                if code is None:
                    continue
                text = T.trial_offer(reason, code)
                markup = inline(
                    [
                        [(T.plan_button_discounted(p, apply_discount(int(p["price"]), int(code["percent"]))), f"buy:{p['id']}")]
                        for p in plans
                    ]
                )
            try:
                await bot.send_message(user_id, text, parse_mode=HTML, reply_markup=markup)
            except Forbidden:
                self.db.mark_blocked(user_id)
            except TelegramError as exc:
                log.info("trial follow-up to %s failed: %s", user_id, exc)
            self.db.set_reminded(service["id"])
            await asyncio.sleep(0.1)

    async def _remind_orders(self, bot: Bot) -> None:
        """Remind customers of an order they left unfinished (ORDER_REMINDER_MINUTES): once an order,
        of the latest one only, and not more than once a day."""
        minutes = self.cfg.order_reminder_minutes
        if minutes <= 0:
            return
        now = int(time.time())
        for order in self.db.orders_to_remind(now - ORDER_REMINDER_MAX_HOURS * 3600, now - minutes * 60):
            user_id = order["tg_id"]
            plan = self.db.get_plan(order["plan_id"])
            skip = (
                plan is None
                or not plan["active"]
                or self.db.has_later_order(user_id, order["id"])  # that one is the one to remind of
                or self.db.order_reminded_since(user_id, now - ORDER_REMINDER_REST_HOURS * 3600)
            )
            self.db.set_order_reminded(order["id"], sent=not skip)
            if skip:
                continue
            if order["status"] == "draft":
                if not order["discount_code"]:
                    order = self._apply_personal_code(order)  # a discount offered since the plan was chosen
                text = T.order_reminder_draft(order, plan, self.cfg.ip_limit)
                markup = self._order_buttons(order)
            else:
                text = T.order_reminder_receipt(order, plan)
                markup = inline([[(T.BTN_SHOW_CARD, f"pay:{order['id']}"), ("❌ انصراف", f"cancel:{order['id']}")]])
            try:
                await bot.send_message(order["tg_id"], text, parse_mode=HTML, reply_markup=markup)
            except Forbidden:
                self.db.mark_blocked(order["tg_id"])
            except TelegramError as exc:
                log.info("order reminder to %s failed: %s", order["tg_id"], exc)
            await asyncio.sleep(0.1)

    async def cmd_trialoffer(self, update: Update, context: Ctx) -> None:
        """/trialoffer [PERCENT [HOURS]]: the first-purchase discount sent when a free trial ends. 0 = off."""
        message = update.effective_message
        if context.args:
            numbers = [en_digits(arg) for arg in context.args]
            if len(numbers) > 2 or not all(n.isascii() and n.isdigit() and len(n) <= 4 for n in numbers):
                await message.reply_text(T.TRIAL_OFFER_USAGE, parse_mode=HTML)
                return
            percent = int(numbers[0])
            hours = int(numbers[1]) if len(numbers) == 2 else self.shop.trial_offer()[1]
            if not (0 <= percent <= 90 and 1 <= hours <= 720):
                await message.reply_text(T.TRIAL_OFFER_USAGE, parse_mode=HTML)
                return
            self.shop.set_trial_offer(percent, hours)
        percent, hours = self.shop.trial_offer()
        await message.reply_text(T.trial_offer_status(percent, hours, *self.db.welcome_code_stats()), parse_mode=HTML)

    # ---- USDT payments -----------------------------------------------------
    async def cmd_usdtrate(self, update: Update, context: Ctx) -> None:
        message = update.effective_message
        if context.args:
            raw = en_digits("".join(context.args))
            for separator in (",", "٬", "،"):
                raw = raw.replace(separator, "")
            if not raw.isdigit() or (int(raw) != 0 and not USDT_RATE_MIN <= int(raw) <= USDT_RATE_MAX):
                await message.reply_text(T.USDT_RATE_USAGE, parse_mode=HTML)
                return
            self.db.set_setting(USDT_RATE_KEY, raw.lstrip("0") or None)
        rate = self.shop.usdt_rate()
        row = self.db.get_setting(USDT_RATE_KEY)
        plans = self.db.list_plans()
        example = None
        if rate > 0 and plans:
            plan = plans[0]
            example = (plan["title"], int(plan["price"]), usdt_for_toman(int(plan["price"]), rate))
        await message.reply_text(
            T.usdt_rate_info(rate, row["updated_at"] if row else None, bool(self.cfg.usdt_wallet), example),
            parse_mode=HTML,
        )

    async def _usdt_loop(self, app: Application) -> None:
        await asyncio.sleep(15)
        while True:
            try:
                delay = await self._check_usdt(app.bot)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("USDT check failed")
                delay = USDT_RETRY
            await asyncio.sleep(delay)

    async def _check_usdt(self, bot: Bot) -> int:
        """One round of the USDT watcher: deliver orders whose payment arrived, then close the ones whose
        time ran out. Returns the seconds to wait before the next round."""
        now = int(time.time())
        orders = self.db.usdt_watch_orders(now - USDT_WATCH_HOURS * 3600)
        failed = False
        if orders and self.tron is not None:
            since_ms = min(o["usdt_at"] for o in orders) * 1000 - CLOCK_SLACK_MS
            try:
                transfers = await self.tron.incoming_usdt(self.cfg.usdt_wallet, since_ms)
            except TronError as exc:
                failed = True
                await self._usdt_trouble(bot, str(exc), now)
            else:
                await self._usdt_recovered(bot)
                for transfer in transfers:
                    if not self.db.usdt_transfer_seen(transfer.tx_id):
                        await self._handle_transfer(bot, transfer)
        await self._expire_usdt_orders(bot, now)
        if not orders:
            return USDT_IDLE
        if failed:
            return USDT_RETRY
        paying = any(
            o["pay_method"] == "usdt" and o["status"] == "awaiting_receipt" and self.shop.usdt_deadline(o) > now
            for o in orders
        )
        return USDT_POLL if paying else USDT_LATE_POLL

    async def _handle_transfer(self, bot: Bot, transfer: Transfer) -> None:
        orders = self.db.usdt_watch_orders(int(time.time()) - USDT_WATCH_HOURS * 3600)
        possible = [o for o in orders if o["usdt_at"] * 1000 - CLOCK_SLACK_MS <= transfer.paid_at]
        match = next((o for o in possible if o["usdt_amount"] == transfer.amount), None)
        transfer_id = self.db.add_usdt_transfer(
            transfer.tx_id, transfer.amount, transfer.sender, transfer.paid_at, match["id"] if match else None
        )
        if transfer_id is None:
            return  # recorded already
        if match is None:
            log.info("USDT transfer %s of %s matched no order", transfer.tx_id, transfer.amount)
            await self._usdt_unmatched(bot, transfer_id, transfer, possible)
            return
        log.info("USDT transfer %s paid order %s", transfer.tx_id, match["id"])
        if self.db.set_usdt_paid(match["id"], transfer.tx_id) and not await self._usdt_paid(bot, match["id"]):
            # Delivered already. If staff approved a screenshot of this very payment, all is well; if the
            # customer switched to card to card and paid that way too, they paid twice.
            if match["pay_method"] != "usdt":
                _, caption = self._receipt_caption(match["id"])
                await self._tell_admins(bot, T.usdt_after_delivery(caption), actor_id=0)

    async def _usdt_paid(self, bot: Bot, order_id: int, staff=None) -> bool:
        """Deliver an order paid in USDT. False if there was nothing to do (delivered already)."""
        if not self.db.move_order(order_id, "processing", USDT_PAYABLE):
            return False
        try:
            await self._deliver(bot, order_id, admin_id=staff.id if staff else None)
        except (ShopError, PanelError) as exc:
            # The order is back in the staff queue; they approve it with the usual button once it's fixed.
            log.error("USDT order %s failed: %s", order_id, exc)
            order = self.db.get_order(order_id)
            try:
                await bot.send_message(order["tg_id"], T.DELIVERY_FAILED_USER)
            except TelegramError:
                pass
            await self._notify_staff(bot, order_id, error=str(exc))
            return True
        by = (staff.first_name or str(staff.id)) if staff else None
        await self._close_receipts(bot, order_id, T.usdt_paid_suffix(by), None)
        order, caption = self._receipt_caption(order_id)
        sale = T.usdt_sale(caption, by, topup=order["kind"] == "topup")
        await self._tell_admins(bot, sale, actor_id=staff.id if staff else 0)
        return True

    async def _usdt_unmatched(self, bot: Bot, transfer_id: int, transfer: Transfer, orders: list[sqlite3.Row]) -> None:
        """Tell the staff about a payment that matched no order, with the closest open orders to pick from."""
        open_orders = [o for o in orders if o["status"] not in ("approved", "processing")]
        open_orders.sort(key=lambda o: abs(o["usdt_amount"] - transfer.amount))
        candidates = [(o, self.db.get_user(o["tg_id"])) for o in open_orders[:3]]
        text = T.usdt_unmatched(transfer.amount, transfer.sender, transfer.paid_at, transfer.tx_id, candidates)
        rows = [[(T.usdt_assign_button(o["id"]), f"utx:{transfer_id}:{o['id']}")] for o, _ in candidates]
        await self._tell_staff(bot, text, inline(rows) if rows else None)

    async def _cb_usdt_assign(self, update: Update, context: Ctx, transfer_id: int, order_id: int) -> None:
        """A staff member says an unmatched transfer paid this order (e.g. the exchange took its fee from it)."""
        query = update.callback_query
        transfer = self.db.get_usdt_transfer(transfer_id)
        order = self.db.get_order(order_id)
        if (
            transfer is None
            or order is None
            or order["usdt_tx"] is not None
            or order["status"] in ("approved", "processing")
            or not self.db.assign_usdt_transfer(transfer_id, order_id)
        ):
            await query.answer(T.USDT_ASSIGN_DONE, show_alert=True)
            return
        self.db.set_usdt_paid(order_id, transfer["tx_id"])
        await query.answer(T.WORKING)
        staff = query.from_user
        await self._mark_decided(query.message, T.usdt_assigned(order_id, staff.first_name or str(staff.id)))
        await self._usdt_paid(context.bot, order_id, staff=staff)

    async def _expire_usdt_orders(self, bot: Bot, now: int) -> None:
        for order in self.db.overdue_usdt_orders(now - USDT_MINUTES * 60 - USDT_GRACE):
            if not self.db.move_order(order["id"], "expired", ("awaiting_receipt",)):
                continue
            try:
                text = T.usdt_expired(order["id"], USDT_WATCH_HOURS, topup=order["kind"] == "topup")
                await bot.send_message(order["tg_id"], text, parse_mode=HTML)
            except Forbidden:
                self.db.mark_blocked(order["tg_id"])
            except TelegramError as exc:
                log.info("could not tell %s that order %s expired: %s", order["tg_id"], order["id"], exc)

    async def _usdt_trouble(self, bot: Bot, error: str, now: int) -> None:
        log.warning("USDT check failed: %s", error)
        if self._usdt_failing_since is None:
            self._usdt_failing_since = now
        if not self._usdt_alerted and now - self._usdt_failing_since >= USDT_ALERT_AFTER:
            self._usdt_alerted = True
            await self._tell_admins(bot, T.usdt_trouble(error), actor_id=0)

    async def _usdt_recovered(self, bot: Bot) -> None:
        if self._usdt_alerted:
            await self._tell_admins(bot, T.USDT_BACK, actor_id=0)
        self._usdt_failing_since = None
        self._usdt_alerted = False

    # ---- server checks from Iran -------------------------------------------
    async def _monitor_endpoints(self) -> list[Endpoint]:
        """The servers to check: MONITOR_TARGETS, or the ones in a customer's subscription (the last list
        that could be read, if none can be now)."""
        if self.cfg.monitor_targets:
            return [Endpoint(*parse_target(target), name=target) for target in self.cfg.monitor_targets]
        for service in self.db.recent_services(3):
            try:
                endpoints = await self.monitor.endpoints(self.shop.sub_link(service), drop=service["email"])
            except MonitorError as exc:
                log.info("server check: could not read the subscription of %s: %s", service["email"], exc)
                continue
            if endpoints:
                saved = [[e.host, e.port, e.name] for e in endpoints]
                if self._setting_json(MONITOR_TARGETS_KEY) != saved:
                    self.db.set_setting(MONITOR_TARGETS_KEY, json.dumps(saved))
                return endpoints
        try:
            return [Endpoint(str(h), int(p), str(n)) for h, p, n in self._setting_json(MONITOR_TARGETS_KEY) or []]
        except (TypeError, ValueError):
            return []

    async def _monitor_loop(self, app: Application) -> None:
        await asyncio.sleep(90)
        while True:
            try:
                delay = await self._run_monitor(app.bot)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("server check failed")
                delay = self.cfg.monitor_minutes * 60
            await asyncio.sleep(delay)

    async def _run_monitor(self, bot: Bot) -> int:
        """One round of server checks; tells the staff what changed. Returns the seconds until the next."""
        interval = self.cfg.monitor_minutes * 60
        endpoints = await self._monitor_endpoints()
        if not endpoints:
            return interval
        now = time.time()
        try:
            result = await self.monitor.check(endpoints)
            if all(p.state == "unknown" for p in result.probes):
                raise MonitorError(result.probes[0].error or "no check-host node answered")
        except MonitorError as exc:
            await self._monitor_trouble(bot, str(exc), now)
            return interval
        await self._monitor_recovered(bot)
        keys = {e.target for e in endpoints}
        self.watcher.keep_only(keys)
        seen = set(self.watcher.seen_up)
        went_bad, recovered = self.watcher.update(result.probes, now)
        self.watcher.seen_up &= keys
        if self.watcher.seen_up != seen:
            self.db.set_setting(MONITOR_SEEN_KEY, json.dumps(sorted(self.watcher.seen_up)))
        if went_bad:
            await self._tell_staff(bot, T.servers_down(went_bad), inline([[(T.BTN_RECHECK, "srv:check")]]))
        if recovered:
            await self._tell_staff(bot, T.servers_back(recovered))
        return MONITOR_RECHECK if self.watcher.needs_recheck() else interval

    async def _monitor_trouble(self, bot: Bot, error: str, now: float) -> None:
        log.warning("server check failed: %s", error)
        if self._monitor_failing_since is None:
            self._monitor_failing_since = now
        if not self._monitor_alerted and now - self._monitor_failing_since >= MONITOR_ALERT_AFTER:
            self._monitor_alerted = True
            await self._tell_admins(bot, T.monitor_trouble(error), actor_id=0)

    async def _monitor_recovered(self, bot: Bot) -> None:
        if self._monitor_alerted:
            await self._tell_admins(bot, T.MONITOR_BACK, actor_id=0)
        self._monitor_failing_since = None
        self._monitor_alerted = False

    async def cmd_servers(self, update: Update, context: Ctx) -> None:
        message = update.effective_message
        if self.monitor is None:
            await message.reply_text(T.MONITOR_OFF)
            return
        if self._servers_running:
            await message.reply_text(T.MONITOR_BUSY)
            return
        self._servers_running = True
        waiting = await message.reply_text(T.MONITOR_CHECKING)
        context.application.create_task(self._servers_report(context.bot, waiting))

    async def _cb_servers(self, update: Update, context: Ctx) -> None:
        query = update.callback_query
        if self.monitor is None or self._servers_running:
            await query.answer(T.MONITOR_OFF if self.monitor is None else T.MONITOR_BUSY, show_alert=True)
            return
        self._servers_running = True
        await query.answer()
        waiting = await query.message.reply_text(T.MONITOR_CHECKING)
        context.application.create_task(self._servers_report(context.bot, waiting))

    async def _servers_report(self, bot: Bot, waiting: Message) -> None:
        """/servers: check now (in the background, it takes a while) and replace the waiting message."""
        try:
            endpoints = await self._monitor_endpoints()
            if not endpoints:
                text = T.MONITOR_NO_TARGETS
            else:
                try:
                    result = await self.monitor.check(endpoints)
                    text = T.servers_report(result.probes, result.iran_cities, self.watcher.seen_up)
                except MonitorError as exc:
                    text = T.monitor_trouble(str(exc))
        finally:
            self._servers_running = False
        markup = inline([[(T.BTN_RECHECK, "srv:check")]])
        try:
            await waiting.edit_text(text, parse_mode=HTML, disable_web_page_preview=True, reply_markup=markup)
        except TelegramError:
            await bot.send_message(waiting.chat_id, text, parse_mode=HTML, disable_web_page_preview=True, reply_markup=markup)

    # ---- Iranian relay health ----------------------------------------------
    async def relay_config(self) -> dict:
        """What the relay's check needs (GET /api/relay/config): the monitoring subscription."""
        return {
            "subscription": self.cfg.sub_url_prefix + await self._relay_monitor_sub(),
            "bytes": RELAY_DOWNLOAD_BYTES,
            "min_speed": RELAY_MIN_SPEED,
        }

    async def _relay_monitor_sub(self) -> str:
        """Subscription id of the client the relay's checks connect as. It is made in the panel the first
        time, on every inbound, without traffic, time or device limits, and made again if deleted."""
        try:
            client = await self.panel.get_client(RELAY_MONITOR_EMAIL)
        except PanelError:
            client = None  # not there yet; if the panel is down, adding it fails below too
        if client and client.get("subId"):
            return str(client["subId"])
        if not self.cfg.inbound_ids:
            raise ShopError("INBOUND_IDS is empty")
        sub_id = random_id(16)
        await self.panel.add_client(
            {
                "email": RELAY_MONITOR_EMAIL,
                "subId": sub_id,
                "enable": True,
                "totalGB": 0,
                "expiryTime": 0,
                "limitIp": 0,
                "comment": "health checks from the Iranian relay",
            },
            self.cfg.inbound_ids,
        )
        log.info("relay: made the monitoring client %s", RELAY_MONITOR_EMAIL)
        return sub_id

    async def relay_report(self, bot: Bot, report: dict) -> None:
        """A report from the relay's check (POST /api/relay/report): tell the staff what broke or came back."""
        checks = [
            {"name": str(c.get("name") or "?")[:80], "ok": c.get("ok") is True, "detail": str(c.get("detail") or "")[:300]}
            for c in (report.get("checks") if isinstance(report.get("checks"), list) else [])
            if isinstance(c, dict)
        ]
        error = str(report.get("error") or "")[:500] or (None if checks else "the monitoring subscription has no configs")
        saved = {"at": int(time.time()), "checks": checks, "error": error}
        self.db.set_setting(RELAY_REPORT_KEY, json.dumps(saved, ensure_ascii=False))
        try:
            await self._relay_traffic(bot, report.get("net"))
        except Exception:  # noqa: BLE001 - a fault here must not hide a broken path
            log.exception("relay: could not count the traffic")
        if self._relay_stale_alerted:
            self._relay_stale_alerted = False
            await self._tell_admins(bot, T.RELAY_BACK, actor_id=0)
        if error:
            if not self._relay_error_alerted:
                self._relay_error_alerted = True
                await self._tell_admins(bot, T.relay_error(error), actor_id=0)
            return
        if self._relay_error_alerted:
            self._relay_error_alerted = False
            await self._tell_admins(bot, T.RELAY_FIXED, actor_id=0)
        went_bad = [c for c in checks if not c["ok"] and self._relay_paths.get(c["name"]) is not False]
        came_back = [c for c in checks if c["ok"] and self._relay_paths.get(c["name"]) is False]
        self._relay_paths = {c["name"]: c["ok"] for c in checks}
        if went_bad:
            await self._tell_staff(bot, T.relay_down(went_bad, [c["name"] for c in checks if c["ok"]]))
        if came_back:
            await self._tell_staff(bot, T.relay_back(came_back))

    async def _relay_watch_loop(self, app: Application) -> None:
        while True:
            await asyncio.sleep(RELAY_WATCH_SECONDS)
            try:
                await self._check_relay_reports(app.bot)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("relay watchdog failed")

    async def _check_relay_reports(self, bot: Bot) -> None:
        """Tell the admins once when the relay's reports stop coming (it is down, or cut off from Cloudflare)."""
        last = self._setting_json(RELAY_REPORT_KEY)
        if not isinstance(last, dict) or self._relay_stale_alerted:
            return  # never set up, or told already
        minutes = int((time.time() - int(last.get("at") or 0)) / 60)
        if minutes > self.cfg.relay_stale_minutes:
            self._relay_stale_alerted = True
            await self._tell_admins(bot, T.relay_stale(minutes), actor_id=0)

    async def cmd_tunnels(self, update: Update, context: Ctx) -> None:
        message = update.effective_message
        last = self._setting_json(RELAY_REPORT_KEY)
        if not self.cfg.relay_secret:
            await message.reply_text(T.RELAY_OFF)
        elif not isinstance(last, dict):
            await message.reply_text(T.RELAY_NO_REPORT)
        else:
            now = int(time.time())
            usage = traffic.usage(self._relay_traffic_state(), self.cfg.relay_traffic_both, now)
            await message.reply_text(T.relay_status(last, now, usage), parse_mode=HTML)

    # ---- the relay's traffic allowance ---------------------------------------
    def _relay_traffic_state(self) -> dict:
        state = self._setting_json(RELAY_TRAFFIC_KEY)
        return state if isinstance(state, dict) else {}

    async def _relay_traffic(self, bot: Bot, net: object) -> None:
        """Count the traffic from the counters in the relay's report, and warn the admins before it runs out."""
        if not isinstance(net, dict):
            return  # an older check script: it sends no counters
        try:
            rx, tx = int(net["rx"]), int(net["tx"])
        except (KeyError, TypeError, ValueError):
            return
        if not (0 <= rx < 2**63 and 0 <= tx < 2**63):
            return
        now = int(time.time())
        state = traffic.add_counters(self._relay_traffic_state(), rx, tx, now)
        usage = traffic.usage(state, self.cfg.relay_traffic_both, now)
        level, soon, stale = None, False, False
        if usage is not None:
            state, level, soon, stale = traffic.due_alerts(state, usage, now)
        self.db.set_setting(RELAY_TRAFFIC_KEY, json.dumps(state))
        if level is not None:
            await self._tell_admins(bot, T.relay_traffic_level(level, usage), actor_id=0)
        elif soon:
            await self._tell_admins(bot, T.relay_traffic_soon(usage), actor_id=0)
        if stale:
            await self._tell_admins(bot, T.relay_traffic_stale(usage, now), actor_id=0)

    async def cmd_traffic(self, update: Update, context: Ctx) -> None:
        """/traffic: the relay's traffic allowance. /traffic USED TOTAL (admins): the provider panel's numbers."""
        message = update.effective_message
        if not self.cfg.relay_secret:
            await message.reply_text(T.RELAY_OFF)
            return
        now = int(time.time())
        state = self._relay_traffic_state()
        before = None
        if context.args:
            if not self.cfg.is_admin(update.effective_user.id):
                await message.reply_text(T.RELAY_TRAFFIC_ADMIN_ONLY)
                return
            text = " ".join(context.args)
            if text.strip().lower() in ("off", "خاموش"):
                state = traffic.unsync(state)
            else:
                numbers = traffic.parse_numbers(text)
                if numbers is None:
                    await message.reply_text(T.RELAY_TRAFFIC_USAGE, parse_mode=HTML)
                    return
                before = traffic.usage(state, self.cfg.relay_traffic_both, now)
                state = traffic.sync(state, *numbers, now)
            self.db.set_setting(RELAY_TRAFFIC_KEY, json.dumps(state))
        usage = traffic.usage(state, self.cfg.relay_traffic_both, now)
        await message.reply_text(T.relay_traffic(usage, traffic.counting(state), now, before), parse_mode=HTML)
