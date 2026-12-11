"""End-to-end flows through the real Telegram handlers, with Telegram and the panel faked."""

import asyncio
import itertools
import json
import time

import pytest
from telegram import Update
from telegram.request import BaseRequest

from salesbot import texts as T
from salesbot.bot import SalesBot
from salesbot.config import load_config
from salesbot.db import DB
from salesbot.logic import Shop
from salesbot.panel import PanelError
from salesbot.utils import GB

ADMIN, USER, FRIEND = 111, 10, 20
BOT_ID = 999


class FakeTelegram(BaseRequest):
    """Answers Bot API calls and records them as (method, parameters)."""

    def __init__(self, members=None):
        self.calls = []
        self.members = members if members is not None else {}
        self._ids = itertools.count(1000)

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    def _message(self, chat_id, **extra):
        return {
            "message_id": next(self._ids),
            "date": int(time.time()),
            "chat": {"id": int(chat_id), "type": "private"},
            "from": {"id": BOT_ID, "is_bot": True, "first_name": "Bot", "username": "test_bot"},
            **extra,
        }

    async def do_request(self, url, method, request_data=None, **kwargs):
        name = url.rsplit("/", 1)[-1]
        params = dict(request_data.parameters) if request_data else {}
        self.calls.append((name, params))
        if name == "getMe":
            result = {"id": BOT_ID, "is_bot": True, "first_name": "Bot", "username": "test_bot"}
        elif name == "getChatMember":
            status = self.members.get(int(params["user_id"]), "left")
            result = {"status": status, "user": {"id": int(params["user_id"]), "is_bot": False, "first_name": "x"}}
        elif name in ("sendMessage", "editMessageText"):
            result = self._message(params.get("chat_id", USER), text=params.get("text", ""))
        elif name in ("sendPhoto", "sendDocument", "editMessageCaption"):
            result = self._message(params.get("chat_id", ADMIN), caption=params.get("caption", ""))
        elif name == "copyMessage":
            result = {"message_id": next(self._ids)}
        else:
            result = True
        return 200, json.dumps({"ok": True, "result": result}).encode()

    def sent(self, method, chat_id=None):
        return [p for m, p in self.calls if m == method and (chat_id is None or int(p.get("chat_id", 0)) == chat_id)]

    def buttons(self, params):
        markup = params.get("reply_markup")
        if isinstance(markup, str):
            markup = json.loads(markup)
        return [b.get("callback_data") for row in (markup or {}).get("inline_keyboard", []) for b in row]


class FakePanel:
    def __init__(self):
        self.clients = {}
        self.deleted = []
        self.fail = False

    async def add_client(self, client, inbound_ids):
        if self.fail:
            raise PanelError("panel down")
        self.clients[client["email"]] = dict(client)

    async def get_client(self, email):
        if email not in self.clients:
            raise PanelError("panel error: record not found")
        return dict(self.clients[email])

    async def reset_traffic(self, email):
        pass

    async def delete_client(self, email):
        if email not in self.clients:
            raise PanelError("panel error: record not found")
        del self.clients[email]
        self.deleted.append(email)

    async def update_client(self, email, changes, record=None):
        self.clients[email].update(changes)

    async def traffic(self, email):
        if email not in self.clients:
            raise PanelError("panel error: record not found")
        c = self.clients[email]
        return {"up": GB, "down": 0, "total": c["totalGB"], "expiryTime": c["expiryTime"], "enable": c.get("enable", True)}

    async def list_inbounds(self):
        return [{"id": 1, "remark": "S1-reality", "port": 8443, "enable": True}]

    async def close(self):
        pass


class Harness:
    def __init__(self, channel="", env=None):
        overrides = env or {}
        env = {
            "BOT_TOKEN": "123:abc",
            "ADMIN_IDS": str(ADMIN),
            "PANEL_URL": "https://127.0.0.1:1/p/",
            "PANEL_TOKEN": "t",
            "INBOUND_IDS": "1,2",
            "SUB_URL_PREFIX": "https://sub.example.com:2096/s/",
            "CARD_NUMBER": "6037-1111-2222-3333",
            "CARD_HOLDER": "Ali",
            "SUPPORT": "@support",
            "CHANNEL": channel,
            **overrides,
        }
        self.cfg = load_config(env)
        self.db = DB(":memory:")
        self.panel = FakePanel()
        self.tg = FakeTelegram()
        self.bot = SalesBot(self.cfg, self.db, Shop(self.cfg, self.db, self.panel), self.panel)
        self.app = self.bot.build()
        self.app.bot._request = (self.tg, self.tg)  # route every Bot API call to the fake
        self._update_ids = itertools.count(1)

    async def __aenter__(self):
        await self.app.initialize()
        return self

    async def __aexit__(self, *exc):
        await self.app.shutdown()

    def _user(self, uid):
        return {"id": uid, "is_bot": False, "first_name": f"U{uid}", "username": f"user{uid}"}

    async def text(self, uid, text):
        message = {
            "message_id": next(self._update_ids),
            "date": int(time.time()),
            "chat": {"id": uid, "type": "private"},
            "from": self._user(uid),
            "text": text,
        }
        if text.startswith("/"):
            message["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
        await self._feed({"message": message})

    async def photo(self, uid, file_id="RECEIPT"):
        message = {
            "message_id": next(self._update_ids),
            "date": int(time.time()),
            "chat": {"id": uid, "type": "private"},
            "from": self._user(uid),
            "photo": [{"file_id": file_id, "file_unique_id": file_id + "u", "width": 90, "height": 90}],
        }
        await self._feed({"message": message})

    async def press(self, uid, data, caption=None, message_id=None):
        message = {
            "message_id": message_id or next(self._update_ids),
            "date": int(time.time()),
            "chat": {"id": uid, "type": "private"},
            "from": {"id": BOT_ID, "is_bot": True, "first_name": "Bot"},
        }
        if caption is not None:
            message["caption"] = caption
            message["photo"] = [{"file_id": "P", "file_unique_id": "Pu", "width": 9, "height": 9}]
        else:
            message["text"] = "menu"
        query = {"id": str(next(self._update_ids)), "from": self._user(uid), "chat_instance": "ci", "data": data, "message": message}
        await self._feed({"callback_query": query})

    async def _feed(self, payload):
        payload["update_id"] = next(self._update_ids)
        await self.app.process_update(Update.de_json(payload, self.app.bot))


def run(coro):
    return asyncio.run(coro)


def last_order(h):
    return h.db.conn.execute("SELECT MAX(id) AS id FROM orders").fetchone()["id"]


def test_renewal_through_menu_and_reminders():
    async def scenario():
        async with Harness() as h:
            small = h.db.add_plan("small", 10, 30, 50000)
            big = h.db.add_plan("big", 60, 60, 200000)
            await h.text(USER, "/start")
            await h.press(USER, f"buy:{small}")
            first = last_order(h)
            await h.press(USER, f"pay:{first}")
            await h.photo(USER)
            await h.press(ADMIN, f"ok:{first}", caption="r")
            service = h.db.user_services(USER)[0]
            email = service["email"]

            # the service is about to expire: the reminder job offers a renewal button
            h.panel.clients[email]["expiryTime"] = int(time.time() * 1000) + 2 * 86_400_000
            await h.bot._send_reminders(h.app)
            reminder = h.tg.sent("sendMessage", USER)[-1]
            assert "۲ روز" in reminder["text"] and f"svc:{service['id']}:renew" in h.tg.buttons(reminder)
            await h.bot._send_reminders(h.app)  # not repeated within a day
            assert h.tg.sent("sendMessage", USER)[-1] == reminder

            await h.press(USER, f"svc:{service['id']}:renew")
            assert f"renew:{service['id']}:{big}" in h.tg.buttons(h.tg.sent("sendMessage", USER)[-1])
            await h.press(USER, f"renew:{service['id']}:{big}")
            renewal = last_order(h)
            assert h.db.get_order(renewal)["kind"] == "renew"
            await h.press(USER, f"pay:{renewal}")
            await h.photo(USER, "R2")
            await h.press(ADMIN, f"ok:{renewal}", caption="r")
            client = h.panel.clients[email]
            assert client["totalGB"] == 60 * GB
            assert client["expiryTime"] > int(time.time() * 1000) + 61 * 86_400_000
            assert "تمدید شد" in h.tg.sent("sendMessage", USER)[-1]["text"]
            assert len(h.db.user_services(USER)) == 1

            # the daily backup sends a valid SQLite file to the admin
            await h.bot._send_backup(h.app)
            assert h.tg.sent("sendDocument", ADMIN)
            assert h.db.dump_bytes().startswith(b"SQLite format 3\x00")

            # someone else cannot use this user's service buttons
            await h.press(FRIEND, f"svc:{service['id']}:link")
            assert h.tg.calls[-1][0] == "answerCallbackQuery" and h.tg.calls[-1][1].get("show_alert")

    run(scenario())


def test_purchase_flow_end_to_end():
    async def scenario():
        async with Harness() as h:
            plan_id = h.db.add_plan("یک‌ماهه", 50, 30, 150000)
            await h.text(USER, "/start")
            assert "خوش اومدی" in h.tg.sent("sendMessage", USER)[-1]["text"]

            await h.text(USER, T.BTN_BUY)
            assert f"buy:{plan_id}" in h.tg.buttons(h.tg.sent("sendMessage", USER)[-1])

            await h.press(USER, f"buy:{plan_id}")
            summary = h.tg.sent("sendMessage", USER)[-1]
            order_id = int(next(b for b in h.tg.buttons(summary) if b.startswith("pay:")).split(":")[1])

            await h.press(USER, f"pay:{order_id}")
            assert "6037-1111-2222-3333" in h.tg.sent("sendMessage", USER)[-1]["text"]
            assert h.db.get_order(order_id)["status"] == "awaiting_receipt"

            await h.photo(USER)
            assert h.db.get_order(order_id)["status"] == "pending"
            to_admin = h.tg.sent("sendPhoto", ADMIN)[-1]
            assert to_admin["photo"] == "RECEIPT"
            assert {f"ok:{order_id}", f"no:{order_id}"} <= set(h.tg.buttons(to_admin))

            await h.photo(USER, "AGAIN")  # a second receipt for the same order is refused politely
            assert h.tg.sent("sendMessage", USER)[-1]["text"] == T.NO_ORDER_FOR_RECEIPT

            await h.press(ADMIN, f"ok:{order_id}", caption="receipt")
            assert h.db.get_order(order_id)["status"] == "approved"
            client = h.panel.clients[f"tg{USER}_{order_id}"]
            assert client["totalGB"] == 50 * GB and client["tgId"] == USER
            delivered = h.tg.sent("sendMessage", USER)[-1]["text"]
            assert "https://sub.example.com:2096/s/" + client["subId"] in delivered
            assert h.tg.sent("sendPhoto", USER)  # QR code
            assert h.tg.sent("editMessageCaption")  # admin message marked as approved

            await h.press(ADMIN, f"ok:{order_id}", caption="receipt")  # double approval is ignored
            assert len(h.panel.clients) == 1

            await h.text(USER, T.BTN_MY)
            info = h.tg.sent("sendMessage", USER)[-1]
            assert "۴۹ گیگ" in info["text"] and "svc:" in " ".join(h.tg.buttons(info))

    run(scenario())


def test_renewal_discount_and_reject():
    async def scenario():
        async with Harness() as h:
            plan_id = h.db.add_plan("p", 20, 30, 100000)
            h.db.add_code("OFF20", 20)
            await h.text(USER, "/start")
            await h.press(USER, f"buy:{plan_id}")
            order_id = last_order(h)
            await h.press(USER, f"disc:{order_id}")
            await h.text(USER, "off20")
            assert "۸۰٬۰۰۰" in h.tg.sent("sendMessage", USER)[-1]["text"]
            assert h.db.get_order(order_id)["final_price"] == 80000

            await h.press(USER, f"pay:{order_id}")
            await h.photo(USER)
            await h.press(ADMIN, f"no:{order_id}", caption="receipt")
            assert h.db.get_order(order_id)["status"] == "rejected"
            assert "تأیید نشد" in h.tg.sent("sendMessage", USER)[-1]["text"]
            assert h.db.get_code("OFF20")["used"] == 0  # rejected orders don't consume codes

    run(scenario())


def test_free_code_delivers_without_receipt_and_panel_failure_reaches_admin():
    async def scenario():
        async with Harness() as h:
            plan_id = h.db.add_plan("p", 20, 30, 100000)
            h.db.add_code("GIFT", 100)
            await h.text(USER, "/start")
            await h.press(USER, f"buy:{plan_id}")
            order_id = last_order(h)
            await h.press(USER, f"disc:{order_id}")
            await h.text(USER, "GIFT")
            h.panel.fail = True
            await h.press(USER, f"pay:{order_id}")
            assert h.tg.sent("sendMessage", USER)[-1]["text"] == T.DELIVERY_FAILED_USER
            assert h.db.get_order(order_id)["status"] == "pending"
            assert "panel down" in h.tg.sent("sendMessage", ADMIN)[-1]["text"]
            h.panel.fail = False
            await h.press(ADMIN, f"ok:{order_id}")
            assert h.db.get_order(order_id)["status"] == "approved"

    run(scenario())


def test_trial_referral_and_forced_join():
    async def scenario():
        async with Harness(channel="@chan") as h:
            h.tg.members = {USER: "member", FRIEND: "left"}
            await h.text(USER, "/start")
            await h.text(USER, T.BTN_TRIAL)
            assert any("اکانت تستت" in p["text"] for p in h.tg.sent("sendMessage", USER))
            await h.text(USER, T.BTN_TRIAL)
            assert "قبلاً اکانت تست گرفتی" in h.tg.sent("sendMessage", USER)[-1]["text"]

            await h.text(USER, T.BTN_REF)
            assert f"start=ref_{USER}" in h.tg.sent("sendMessage", USER)[-1]["text"]

            await h.text(FRIEND, f"/start ref_{USER}")  # not a channel member yet
            assert "join" in h.tg.buttons(h.tg.sent("sendMessage", FRIEND)[-1])
            await h.press(FRIEND, "join")
            assert h.tg.calls[-1][0] == "answerCallbackQuery"
            h.tg.members[FRIEND] = "member"
            await h.press(FRIEND, "join")
            assert "خوش اومدی" in h.tg.sent("sendMessage", FRIEND)[-1]["text"]
            assert h.db.referral_stats(USER) == (1, 0)

            plan_id = h.db.add_plan("p", 20, 30, 100000)
            await h.press(FRIEND, f"buy:{plan_id}")
            order_id = last_order(h)
            await h.press(FRIEND, f"pay:{order_id}")
            await h.photo(FRIEND)
            await h.press(ADMIN, f"ok:{order_id}", caption="receipt")
            reward = h.tg.sent("sendMessage", USER)[-1]["text"]
            assert "کد تخفیف" in reward and h.db.referral_stats(USER) == (1, 1)

    run(scenario())


def test_admin_commands_and_broadcast():
    async def scenario():
        async with Harness() as h:
            await h.text(USER, "/start")
            await h.text(ADMIN, "/start")
            await h.text(USER, "/stats")  # not an admin: ignored
            assert not any("آمار" in p.get("text", "") for p in h.tg.sent("sendMessage", USER))

            await h.text(ADMIN, "/addplan دو ماهه ۱۰۰ گیگ | ۱۰۰ | ۶۰ | ۲۵۰٬۰۰۰")
            plan = h.db.list_plans()[0]
            assert (plan["gb"], plan["days"], plan["price"]) == (100, 60, 250000)
            await h.text(ADMIN, "/addcode yalda 15 10 7")
            assert h.db.get_code("YALDA")["percent"] == 15
            await h.text(ADMIN, "/stats")
            assert "آمار" in h.tg.sent("sendMessage", ADMIN)[-1]["text"]
            await h.text(ADMIN, "/inbounds")
            assert "S1-reality" in h.tg.sent("sendMessage", ADMIN)[-1]["text"]
            await h.text(ADMIN, f"/user {USER}")
            assert str(USER) in h.tg.sent("sendMessage", ADMIN)[-1]["text"]

            await h.text(ADMIN, "/broadcast")
            await h.text(ADMIN, "سلام به همه")
            assert "bc:send" in h.tg.buttons(h.tg.sent("sendMessage", ADMIN)[-1])
            await h.press(ADMIN, "bc:send")
            await asyncio.sleep(0.5)
            copied_to = {int(p["chat_id"]) for p in h.tg.sent("copyMessage")}
            assert copied_to == {USER, ADMIN}
            assert "ارسال تموم شد" in h.tg.sent("sendMessage", ADMIN)[-1]["text"]

    run(scenario())
