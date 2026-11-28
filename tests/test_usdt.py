"""USDT (TRC20) payments: addresses and amounts, the TronGrid client, and the flow from the button to delivery."""

import asyncio
import hashlib
import sqlite3
import time

import httpx
import pytest

from salesbot import texts as T
from salesbot.config import ConfigError, load_config
from salesbot.db import DB
from salesbot.logic import USDT_RATE_KEY
from salesbot.tron import USDT_CONTRACT, Transfer, Tron, TronError, is_tron_address, usdt_for_toman, usdt_text

from test_flows import ADMIN, FRIEND, USER, Harness, last_order

REVIEWER = 222
OTHER = 30
_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def tron_address(seed: int) -> str:
    """A valid TRON address (base58check of 0x41 and 20 bytes) made from a seed."""
    payload = b"\x41" + hashlib.sha256(str(seed).encode()).digest()[:20]
    number = int.from_bytes(payload + hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4], "big")
    text = ""
    while number:
        number, digit = divmod(number, 58)
        text = _B58[digit] + text
    return text


WALLET = tron_address(1)
PAYER = tron_address(2)


def run(coro):
    return asyncio.run(coro)


class FakeTron:
    def __init__(self):
        self.transfers: list[Transfer] = []
        self.fail: str | None = None
        self.calls: list[int] = []

    async def incoming_usdt(self, address, since_ms, max_pages=10):
        assert address == WALLET
        self.calls.append(since_ms)
        if self.fail:
            raise TronError(self.fail)
        return [t for t in self.transfers if t.paid_at >= since_ms]

    async def close(self):
        pass


class UsdtHarness(Harness):
    def __init__(self, env=None):
        super().__init__(env={"USDT_WALLET": WALLET, "REVIEWER_IDS": str(REVIEWER), **(env or {})})

    async def __aenter__(self):
        await super().__aenter__()
        await self.bot.tron.close()
        self.tron = self.bot.tron = FakeTron()
        return self

    def pay(self, amount, tx_id, minutes_ago=0.0):
        self.tron.transfers.append(Transfer(tx_id, amount, PAYER, int((time.time() - minutes_ago * 60) * 1000)))

    def quoted_ago(self, order_id, minutes):
        self.db.conn.execute("UPDATE orders SET usdt_at = usdt_at - ? WHERE id = ?", (int(minutes * 60), order_id))

    def last_text(self, chat_id):
        return self.tg.sent("sendMessage", chat_id)[-1]["text"]

    def alert(self):
        return self.tg.sent("answerCallbackQuery")[-1].get("text")


async def order_with_usdt(h, uid, plan):
    await h.text(uid, "/start")
    await h.press(uid, f"buy:{plan}")
    order_id = last_order(h)
    await h.press(uid, f"usdt:{order_id}")
    return order_id


def item(tx, value, ts, to=WALLET, contract=USDT_CONTRACT, kind="Transfer", decimals=6):
    return {
        "transaction_id": tx,
        "token_info": {"symbol": "USDT", "address": contract, "decimals": decimals, "name": "Tether USD"},
        "block_timestamp": ts,
        "from": PAYER,
        "to": to,
        "type": kind,
        "value": str(value),
    }


def test_addresses_and_amounts():
    assert is_tron_address(USDT_CONTRACT)
    assert is_tron_address(WALLET) and len(WALLET) == 34
    typo = WALLET[:-1] + ("a" if WALLET[-1] != "a" else "b")
    assert not is_tron_address(typo)  # one wrong character fails the checksum
    assert not is_tron_address(WALLET[:-1])
    assert not is_tron_address("0x" + "ab" * 16)
    assert not is_tron_address("T" + "0" * 33)  # 0 is not a base58 character

    assert usdt_for_toman(150_000, 100_000) == 1_500_000
    assert usdt_for_toman(50_000, 110_000) == 460_000  # 0.4545... rounded up to a cent
    assert usdt_for_toman(1, 100_000) == 10_000
    assert (usdt_text(1_500_000), usdt_text(1_234_567), usdt_text(10_000)) == ("1.50", "1.234567", "0.01")


def test_wallet_setting_is_checked():
    env = {
        "BOT_TOKEN": "1:a",
        "ADMIN_IDS": "1",
        "PANEL_URL": "https://x/",
        "PANEL_TOKEN": "t",
        "SUB_URL_PREFIX": "https://s/",
        "CARD_NUMBER": "1",
    }
    assert load_config(env).usdt_wallet == ""
    cfg = load_config({**env, "USDT_WALLET": f" {WALLET} ", "TRONGRID_API_KEY": "k"})
    assert (cfg.usdt_wallet, cfg.trongrid_api_key) == (WALLET, "k")
    with pytest.raises(ConfigError, match="USDT_WALLET"):
        load_config({**env, "USDT_WALLET": WALLET[:-1] + "x"})


def test_trongrid_client_reads_only_real_usdt_payments():
    seen = []

    def handler(request):
        seen.append(request)
        if "fingerprint" not in request.url.params:  # newest first
            data = [
                item("look-alike", 1_500_000, 3002, contract=tron_address(9)),
                item("not-to-us", 1_500_000, 3001, to=PAYER),
                item("a1", 1_500_000, 3000),
            ]
            return httpx.Response(200, json={"success": True, "data": data, "meta": {"fingerprint": "page2"}})
        data = [item("a0", 2_000_000, 2000), item("approval", 5, 1999, kind="Approval"), item("d8", 1, 1998, decimals=8), {"x": 1}]
        return httpx.Response(200, json={"success": True, "data": data, "meta": {}})

    async def scenario():
        tron = Tron("KEY", transport=httpx.MockTransport(handler))
        try:
            return await tron.incoming_usdt(WALLET, 1234)
        finally:
            await tron.close()

    transfers = run(scenario())
    assert transfers == [Transfer("a0", 2_000_000, PAYER, 2000), Transfer("a1", 1_500_000, PAYER, 3000)]  # oldest first
    first = seen[0]
    assert first.url.path == f"/v1/accounts/{WALLET}/transactions/trc20"
    assert first.headers["TRON-PRO-API-KEY"] == "KEY"
    params = first.url.params
    assert (params["only_confirmed"], params["only_to"], params["contract_address"], params["min_timestamp"]) == (
        "true",
        "true",
        USDT_CONTRACT,
        "1234",
    )
    assert seen[1].url.params["fingerprint"] == "page2"


def test_trongrid_errors():
    async def fails(handler, api_key=""):
        tron = Tron(api_key, transport=httpx.MockTransport(handler))
        try:
            with pytest.raises(TronError):
                await tron.incoming_usdt(WALLET, 0)
        finally:
            await tron.close()

    def unreachable(request):
        raise httpx.ConnectError("no route")

    for response in (
        httpx.Response(429, text="slow down"),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json={"success": False, "error": "bad address"}),
        httpx.Response(200, json=[1, 2]),
    ):
        run(fails(lambda request, response=response: response))
    run(fails(unreachable))

    keys = []

    def no_key(request):
        keys.append(request.headers.get("TRON-PRO-API-KEY"))
        return httpx.Response(200, json={"success": True, "data": [], "meta": {}})

    async def without_key():
        tron = Tron(transport=httpx.MockTransport(no_key))
        assert await tron.incoming_usdt(WALLET, 0) == []
        await tron.close()

    run(without_key())
    assert keys == [None]


def test_usdt_payment_is_found_and_delivered():
    async def scenario():
        async with UsdtHarness() as h:
            plan = h.db.add_plan("p", 20, 30, 150000)
            await h.text(USER, "/start")
            await h.press(USER, f"buy:{plan}")
            assert f"usdt:{last_order(h)}" not in h.tg.buttons(h.tg.sent("sendMessage", USER)[-1])  # no rate yet

            await h.text(ADMIN, "/start")
            await h.text(ADMIN, "/usdtrate ۱۰۰٬۰۰۰")
            reply = h.last_text(ADMIN)
            assert "۱۰۰٬۰۰۰ تومان" in reply and "<code>1.50</code>" in reply and "فعاله" in reply

            assert await h.bot._check_usdt(h.app.bot) == 20 and h.tron.calls == []  # nothing to watch yet

            order_id = await order_with_usdt(h, USER, plan)
            summary = [p for p in h.tg.sent("sendMessage", USER) if f"usdt:{order_id}" in h.tg.buttons(p)]
            assert summary and f"pay:{order_id}" in h.tg.buttons(summary[-1])
            text = h.last_text(USER)
            assert "<code>1.50</code> USDT" in text and WALLET in text and "TRC20" in text
            order = h.db.get_order(order_id)
            assert (order["status"], order["pay_method"], order["usdt_amount"]) == ("awaiting_receipt", "usdt", 1_500_000)

            await h.press(USER, f"usdt:{order_id}")  # pressed again: same amount
            assert h.db.get_order(order_id)["usdt_amount"] == 1_500_000
            friend_order = await order_with_usdt(h, FRIEND, plan)
            assert h.db.get_order(friend_order)["usdt_amount"] == 1_510_000  # unique: a cent more

            assert await h.bot._check_usdt(h.app.bot) == 20
            assert h.db.get_order(order_id)["status"] == "awaiting_receipt"

            h.pay(1_500_000, "tx1")
            await h.bot._check_usdt(h.app.bot)
            order = h.db.get_order(order_id)
            assert (order["status"], order["usdt_tx"]) == ("approved", "tx1")
            assert "اشتراکت آماده‌ست" in h.last_text(USER)
            sale = h.last_text(ADMIN)
            assert "پرداخت تتر رسید" in sale and "<code>1.50</code>" in sale and "tronscan.org/#/transaction/tx1" in sale
            assert h.db.get_order(friend_order)["status"] == "awaiting_receipt"

            services = len(h.panel.clients)
            await h.bot._check_usdt(h.app.bot)  # the same transfer is never used twice
            assert len(h.panel.clients) == services

            # once paid, the amount is free again
            other_order = await order_with_usdt(h, OTHER, plan)
            assert h.db.get_order(other_order)["usdt_amount"] == 1_500_000

            stats = h.db.stats()
            assert (stats["usdt_30d"], stats["usdt_micro_30d"]) == (1, 1_500_000)
            await h.text(ADMIN, "/stats")
            assert "💎 پرداخت با تتر ۳۰ روز اخیر: ۱ سفارش، 1.50 USDT" in h.last_text(ADMIN)
            await h.text(ADMIN, f"/user {USER}")
            assert "💎 تتر" in h.last_text(ADMIN)

    run(scenario())


def test_other_amounts_go_to_the_staff():
    async def scenario():
        async with UsdtHarness() as h:
            plan = h.db.add_plan("p", 20, 30, 150000)
            h.db.set_setting(USDT_RATE_KEY, "100000")
            first = await order_with_usdt(h, USER, plan)
            h.quoted_ago(first, 10)
            second = await order_with_usdt(h, FRIEND, plan)
            assert h.db.get_order(second)["usdt_amount"] == 1_510_000

            # second's amount, but sent before second got it: it can't be second's payment
            h.pay(1_510_000, "early", minutes_ago=5)
            await h.bot._check_usdt(h.app.bot)
            assert h.db.get_order(second)["status"] == "awaiting_receipt"
            early = h.db.conn.execute("SELECT * FROM usdt_transfers WHERE tx_id = 'early'").fetchone()
            assert early["order_id"] is None
            alert = h.tg.sent("sendMessage", REVIEWER)[-1]
            assert "با هیچ سفارشی جور نشد" in alert["text"] and "<code>1.51</code>" in alert["text"]
            assert h.tg.buttons(alert) == [f"utx:{early['id']}:{first}"]

            # an exchange took its fee from the amount: both orders are offered, the closest first
            h.pay(1_450_000, "short")
            await h.bot._check_usdt(h.app.bot)
            short = h.db.conn.execute("SELECT id FROM usdt_transfers WHERE tx_id = 'short'").fetchone()["id"]
            alert = h.tg.sent("sendMessage", ADMIN)[-1]
            assert h.tg.buttons(alert) == [f"utx:{short}:{first}", f"utx:{short}:{second}"]
            assert len(h.tg.sent("sendMessage", REVIEWER)) == 2  # reviewers get these too

            edits = len(h.tg.sent("editMessageText"))
            await h.press(USER, f"utx:{short}:{second}")  # customers can't
            assert h.db.get_order(second)["status"] == "awaiting_receipt"
            assert len(h.tg.sent("editMessageText")) == edits

            await h.press(REVIEWER, f"utx:{short}:{second}")
            order = h.db.get_order(second)
            assert (order["status"], order["usdt_tx"], order["decided_by"]) == ("approved", "short", REVIEWER)
            assert "اشتراکت آماده‌ست" in h.last_text(FRIEND)
            assert "وصل شد" in h.tg.sent("editMessageText")[-1]["text"]
            assert "واریز تتر به سفارش وصل شد" in h.last_text(ADMIN) and "U222" in h.last_text(ADMIN)

            await h.press(ADMIN, f"utx:{short}:{first}")  # the same transfer, a second time
            assert h.alert() == T.USDT_ASSIGN_DONE
            assert h.db.get_order(first)["status"] == "awaiting_receipt"
            assert h.db.stats()["usdt_micro_30d"] == 1_450_000  # what actually arrived

    run(scenario())


def test_usdt_order_expires_and_a_late_payment_still_delivers():
    async def scenario():
        async with UsdtHarness() as h:
            plan = h.db.add_plan("p", 20, 30, 150000)
            h.db.set_setting(USDT_RATE_KEY, "100000")
            order_id = await order_with_usdt(h, USER, plan)

            h.quoted_ago(order_id, 61)  # deadline passed, but a payment may still be confirming
            await h.bot._check_usdt(h.app.bot)
            assert h.db.get_order(order_id)["status"] == "awaiting_receipt"
            h.quoted_ago(order_id, 3)
            assert await h.bot._check_usdt(h.app.bot) == 60  # only late payments now: checked less often
            assert h.db.get_order(order_id)["status"] == "expired"
            assert "مهلت پرداخت تتر برای سفارش" in h.last_text(USER)
            await h.press(USER, f"usdt:{order_id}")
            assert h.alert() == T.ORDER_NOT_EDITABLE

            # the customer sends a screenshot: it goes to the staff, with the amount to look for
            await h.photo(USER, "SHOT")
            assert h.db.get_order(order_id)["status"] == "pending"
            receipt = h.tg.sent("sendPhoto", ADMIN)[-1]
            assert "با تتر: <code>1.50</code> USDT" in receipt["caption"]

            h.pay(1_500_000, "late")
            await h.bot._check_usdt(h.app.bot)
            assert h.db.get_order(order_id)["status"] == "approved"
            assert "اشتراکت آماده‌ست" in h.last_text(USER)
            edited = h.tg.sent("editMessageCaption")
            assert edited and all("با پرداخت تتر خودکار تأیید شد" in p["caption"] for p in edited)

            # after a day an unpaid order is no longer watched, and a photo is not taken as its receipt
            stale = await order_with_usdt(h, FRIEND, plan)
            h.quoted_ago(stale, 25 * 60)
            await h.bot._check_usdt(h.app.bot)
            assert h.db.get_order(stale)["status"] == "expired"
            assert all(o["id"] != stale for o in h.db.usdt_watch_orders(int(time.time()) - 86400))
            await h.photo(FRIEND, "LATE")
            assert h.last_text(FRIEND) == T.NO_ORDER_FOR_RECEIPT

    run(scenario())


def test_buttons_rate_command_and_switching_to_card():
    async def scenario():
        async with UsdtHarness() as h:
            plan = h.db.add_plan("p", 20, 30, 150000)
            h.db.add_code("FREE", 100)
            await h.text(ADMIN, "/start")
            await h.text(ADMIN, "/usdtrate")
            assert "خاموشه" in h.last_text(ADMIN)
            for bad in ("abc", "500", "1.5"):
                await h.text(ADMIN, f"/usdtrate {bad}")
                assert h.last_text(ADMIN) == T.USDT_RATE_USAGE
            await h.text(ADMIN, "/usdtrate 1,200,000")
            assert "نه ریال" in h.last_text(ADMIN)
            await h.text(ADMIN, "/usdtrate 100000")
            calls = len(h.tg.calls)
            await h.text(USER, "/usdtrate 1")  # admins only
            assert len(h.tg.calls) == calls and h.db.get_setting(USDT_RATE_KEY)["value"] == "100000"

            order_id = await order_with_usdt(h, USER, plan)
            await h.press(USER, f"pay:{order_id}")  # changed their mind: card to card
            order = h.db.get_order(order_id)
            assert (order["status"], order["pay_method"], order["usdt_amount"]) == ("awaiting_receipt", "card", 1_500_000)
            h.quoted_ago(order_id, 120)
            await h.bot._check_usdt(h.app.bot)
            assert h.db.get_order(order_id)["status"] == "awaiting_receipt"  # card orders don't expire
            h.pay(1_500_000, "still")  # but the USDT amount still works
            await h.bot._check_usdt(h.app.bot)
            assert h.db.get_order(order_id)["status"] == "approved"

            await h.press(USER, f"buy:{plan}")
            free = last_order(h)
            await h.press(USER, f"disc:{free}")
            await h.text(USER, "FREE")
            assert f"usdt:{free}" not in h.tg.buttons(h.tg.sent("sendMessage", USER)[-1])  # nothing to pay
            await h.press(USER, f"usdt:{free}")
            assert h.alert() == T.ORDER_NOT_EDITABLE

            await h.press(USER, f"buy:{plan}")
            later = last_order(h)
            await h.text(ADMIN, "/usdtrate 0")
            assert "خاموشه" in h.last_text(ADMIN)
            await h.press(USER, f"usdt:{later}")
            assert h.alert() == T.USDT_OFF
            await h.press(USER, f"buy:{plan}")
            assert f"usdt:{last_order(h)}" not in h.tg.buttons(h.tg.sent("sendMessage", USER)[-1])

    run(scenario())


def test_payment_for_an_order_already_approved_by_hand():
    async def scenario():
        async with UsdtHarness() as h:
            plan = h.db.add_plan("p", 20, 30, 150000)
            h.db.set_setting(USDT_RATE_KEY, "100000")
            await h.text(ADMIN, "/start")

            # a screenshot of the USDT payment was approved before the watcher saw it: nothing more to do
            shot = await order_with_usdt(h, USER, plan)
            await h.photo(USER, "SHOT")
            await h.press(ADMIN, f"ok:{shot}", caption="r")
            assert h.db.get_order(shot)["status"] == "approved"
            sent = len(h.tg.calls)
            h.pay(1_500_000, "same")
            await h.bot._check_usdt(h.app.bot)
            assert h.db.get_order(shot)["usdt_tx"] == "same"
            assert len(h.tg.calls) == sent and len(h.panel.clients) == 1

            # switched to card, paid by card and was approved, then the USDT arrived too: the admins hear of it
            twice = await order_with_usdt(h, FRIEND, plan)
            await h.press(FRIEND, f"pay:{twice}")
            await h.photo(FRIEND, "CARD")
            await h.press(ADMIN, f"ok:{twice}", caption="r")
            h.pay(1_500_000, "again")
            await h.bot._check_usdt(h.app.bot)
            assert "قبلاً تحویل شده بود" in h.last_text(ADMIN) and len(h.panel.clients) == 2

    run(scenario())


def test_trongrid_failures_are_reported_once():
    async def scenario():
        async with UsdtHarness() as h:
            plan = h.db.add_plan("p", 20, 30, 150000)
            h.db.set_setting(USDT_RATE_KEY, "100000")
            await order_with_usdt(h, USER, plan)
            h.tron.fail = "TronGrid answered HTTP 503"
            assert await h.bot._check_usdt(h.app.bot) == 60

            def alerts():
                return [p for p in h.tg.sent("sendMessage", ADMIN) if "کار نمی‌کنه" in p["text"]]

            assert not alerts()  # short hiccups stay quiet
            h.bot._usdt_failing_since -= 601
            await h.bot._check_usdt(h.app.bot)
            await h.bot._check_usdt(h.app.bot)
            assert len(alerts()) == 1 and "503" in alerts()[0]["text"]
            h.tron.fail = None
            await h.bot._check_usdt(h.app.bot)
            assert h.last_text(ADMIN) == T.USDT_BACK
            await h.bot._check_usdt(h.app.bot)
            assert [p["text"] for p in h.tg.sent("sendMessage", ADMIN)].count(T.USDT_BACK) == 1

    run(scenario())


def test_no_usdt_without_a_wallet():
    async def scenario():
        async with Harness() as h:
            assert h.bot.tron is None
            plan = h.db.add_plan("p", 20, 30, 150000)
            h.db.set_setting(USDT_RATE_KEY, "100000")
            await h.text(USER, "/start")
            await h.press(USER, f"buy:{plan}")
            assert h.tg.buttons(h.tg.sent("sendMessage", USER)[-1]) == [f"disc:{last_order(h)}", f"pay:{last_order(h)}", f"cancel:{last_order(h)}"]

    run(scenario())


def test_old_database_gets_the_usdt_columns(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE orders (id INTEGER PRIMARY KEY AUTOINCREMENT, tg_id INTEGER NOT NULL, plan_id INTEGER NOT NULL,"
        " kind TEXT NOT NULL, service_id INTEGER, price INTEGER NOT NULL, final_price INTEGER NOT NULL,"
        " discount_code TEXT, status TEXT NOT NULL, receipt_file_id TEXT, receipt_kind TEXT,"
        " created_at INTEGER NOT NULL, decided_at INTEGER, decided_by INTEGER)"
    )
    conn.execute(
        "INSERT INTO orders (tg_id, plan_id, kind, price, final_price, status, created_at) VALUES (1, 1, 'new', 9, 9, 'approved', 0)"
    )
    conn.commit()
    conn.close()
    db = DB(str(path))
    order = db.get_order(1)
    assert (order["pay_method"], order["usdt_amount"], order["usdt_at"], order["usdt_tx"]) == (None, None, None, None)
    assert db.stats()["usdt_30d"] == 0
    db.set_setting("k", "v")
    assert db.get_setting("k")["value"] == "v"
    db.set_setting("k", None)
    assert db.get_setting("k") is None
