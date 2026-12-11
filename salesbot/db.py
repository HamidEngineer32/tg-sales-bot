"""SQLite storage for users, plans, orders, services, discount codes, referrals, USDT payments and wallets."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    tg_id        INTEGER PRIMARY KEY,
    username     TEXT,
    first_name   TEXT,
    referrer_id  INTEGER,
    joined_at    INTEGER NOT NULL,
    trial_used   INTEGER NOT NULL DEFAULT 0,
    blocked      INTEGER NOT NULL DEFAULT 0,
    source       TEXT,                         -- the ad link a new user came from (/start ad_<name>)
    balance      INTEGER NOT NULL DEFAULT 0    -- the wallet, in Toman; every change is in balance_log
);
CREATE TABLE IF NOT EXISTS plans (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    title   TEXT NOT NULL,
    gb      REAL NOT NULL,
    days    INTEGER NOT NULL,
    price   INTEGER NOT NULL,
    active  INTEGER NOT NULL DEFAULT 1,
    reseller_price INTEGER                -- what resellers pay; NULL = not sold to resellers
);
CREATE TABLE IF NOT EXISTS orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id           INTEGER NOT NULL,
    plan_id         INTEGER NOT NULL,
    kind            TEXT NOT NULL,              -- 'new', 'renew', 'topup' (of the wallet; plan_id is 0),
                                                -- or by staff: 'manual', 'manual_renew'
    service_id      INTEGER,
    price           INTEGER NOT NULL,
    final_price     INTEGER NOT NULL,
    discount_code   TEXT,
    gb              REAL,                       -- size and length promised when the order was made
    days            INTEGER,
    status          TEXT NOT NULL,              -- draft, awaiting_receipt, pending, processing, approved, rejected,
                                                -- cancelled, expired (a USDT order not paid in time)
    receipt_file_id TEXT,
    receipt_kind    TEXT,                       -- 'photo' or 'document'
    created_at      INTEGER NOT NULL,
    decided_at      INTEGER,
    decided_by      INTEGER,
    pay_method      TEXT,                       -- 'card', 'usdt' or 'wallet': the payment button pressed last
    usdt_amount     INTEGER,                    -- the order's unique USDT amount, in micro-USDT
    usdt_at         INTEGER,                    -- when that amount was given (unix seconds)
    usdt_tx         TEXT,                       -- the TRON transaction that paid it
    reminded_at     INTEGER                     -- when the customer was reminded of it, left unfinished
                                                -- (0 = looked at and not reminded, NULL = not looked at yet)
);
CREATE TABLE IF NOT EXISTS services (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id        INTEGER NOT NULL,
    email        TEXT NOT NULL UNIQUE,
    sub_id       TEXT NOT NULL,
    plan_id      INTEGER,
    is_trial     INTEGER NOT NULL DEFAULT 0,
    active       INTEGER NOT NULL DEFAULT 1,
    created_at   INTEGER NOT NULL,
    reminded_at  INTEGER NOT NULL DEFAULT 0,
    reseller_id  INTEGER,                      -- made by this reseller for a customer of theirs (tg_id is theirs too)
    customer     TEXT                          -- the reseller's name for that customer
);
CREATE TABLE IF NOT EXISTS discount_codes (
    code        TEXT PRIMARY KEY,
    percent     INTEGER NOT NULL,
    max_uses    INTEGER NOT NULL DEFAULT 0,     -- 0 = unlimited
    used        INTEGER NOT NULL DEFAULT 0,
    expires_at  INTEGER,                        -- unix seconds, NULL = never
    owner_id    INTEGER,                        -- set for referral rewards: only the owner can use it
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS discount_uses (
    code      TEXT NOT NULL,
    tg_id     INTEGER NOT NULL,
    order_id  INTEGER NOT NULL,
    used_at   INTEGER NOT NULL,
    PRIMARY KEY (code, tg_id)
);
CREATE TABLE IF NOT EXISTS referrals (
    referred_id  INTEGER PRIMARY KEY,
    referrer_id  INTEGER NOT NULL,
    rewarded     INTEGER NOT NULL DEFAULT 0,
    created_at   INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS receipt_messages (
    order_id    INTEGER NOT NULL,               -- the copies of a receipt sent to the staff
    chat_id     INTEGER NOT NULL,
    message_id  INTEGER NOT NULL,
    PRIMARY KEY (order_id, chat_id, message_id)
);
CREATE TABLE IF NOT EXISTS usdt_transfers (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    tx_id     TEXT NOT NULL UNIQUE,             -- every incoming USDT payment the bot has looked at
    amount    INTEGER NOT NULL,                 -- micro-USDT
    sender    TEXT,
    paid_at   INTEGER NOT NULL,                 -- block time, unix milliseconds
    order_id  INTEGER,                          -- the order it paid; NULL = it matched no order
    seen_at   INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS balance_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,  -- every change of a wallet
    tg_id       INTEGER NOT NULL,
    amount      INTEGER NOT NULL,               -- Toman: above zero is money in, below zero money out
    kind        TEXT NOT NULL,                  -- 'topup', 'payment' (of an order), 'refund' (of one), 'staff'
    order_id    INTEGER,                        -- the top-up order, or the order paid or refunded
    staff_id    INTEGER,                        -- who changed it by hand
    note        TEXT,
    balance     INTEGER NOT NULL,               -- the wallet after this change
    created_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_balance_log_tg ON balance_log(tg_id);
CREATE TABLE IF NOT EXISTS resellers (
    tg_id       INTEGER PRIMARY KEY,            -- sellers who make subscriptions for their own customers,
    note        TEXT,                           -- paid from their wallet at the plans' reseller prices
    active      INTEGER NOT NULL DEFAULT 1,
    added_by    INTEGER,
    created_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS reseller_requests (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,  -- users asking from the bot to become resellers
    tg_id       INTEGER NOT NULL,
    note        TEXT,                               -- what they wrote about themselves
    status      TEXT NOT NULL DEFAULT 'pending',    -- pending, approved, rejected
    created_at  INTEGER NOT NULL,
    decided_by  INTEGER,
    decided_at  INTEGER
);
CREATE TABLE IF NOT EXISTS settings (
    key         TEXT PRIMARY KEY,               -- values the admins change from Telegram, e.g. the USDT rate
    value       TEXT NOT NULL,
    updated_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS idx_services_tg ON services(tg_id);
"""


def _now() -> int:
    return int(time.time())


class _Short(Exception):
    """A wallet did not hold a price: rolls the transaction back."""


class DB:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Add the columns that databases made by older versions don't have yet."""
        added = (
            ("orders", "gb", "REAL"),
            ("orders", "days", "INTEGER"),
            ("users", "source", "TEXT"),
            ("orders", "pay_method", "TEXT"),
            ("orders", "usdt_amount", "INTEGER"),
            ("orders", "usdt_at", "INTEGER"),
            ("orders", "usdt_tx", "TEXT"),
            ("orders", "reminded_at", "INTEGER"),
            ("users", "balance", "INTEGER NOT NULL DEFAULT 0"),
            ("plans", "reseller_price", "INTEGER"),
            ("services", "reseller_id", "INTEGER"),
            ("services", "customer", "TEXT"),
        )
        for table, column, kind in added:
            columns = {row["name"] for row in self.conn.execute(f"PRAGMA table_info({table})")}
            if column not in columns:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_services_reseller ON services(reseller_id)")

    def dump_bytes(self) -> bytes:
        """A consistent copy of the whole database as an SQLite file image (for backups)."""
        copy = sqlite3.connect(":memory:")
        try:
            self.conn.backup(copy)
            return copy.serialize()
        finally:
            copy.close()

    def _one(self, sql: str, args: tuple = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, args).fetchone()

    def _all(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, args).fetchall()

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        """All the statements inside happen, or none of them does."""
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        self.conn.execute("COMMIT")

    def _run(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        return self.conn.execute(sql, args)

    # ---- users -------------------------------------------------------------
    def upsert_user(self, tg_id: int, username: str | None, first_name: str | None) -> bool:
        """Insert or refresh a user. Returns True when the user is new."""
        cur = self._run(
            "INSERT OR IGNORE INTO users (tg_id, username, first_name, joined_at) VALUES (?, ?, ?, ?)",
            (tg_id, username, first_name, _now()),
        )
        if cur.rowcount == 0:
            self._run(
                "UPDATE users SET username = ?, first_name = ?, blocked = 0 WHERE tg_id = ?",
                (username, first_name, tg_id),
            )
            return False
        return True

    def get_user(self, tg_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM users WHERE tg_id = ?", (tg_id,))

    def find_user(self, query: str) -> sqlite3.Row | None:
        query = query.lstrip("@")
        if query.isdigit():
            return self.get_user(int(query))
        return self._one("SELECT * FROM users WHERE lower(username) = lower(?)", (query,))

    def set_source(self, tg_id: int, source: str) -> None:
        self._run("UPDATE users SET source = ? WHERE tg_id = ? AND source IS NULL", (source, tg_id))

    def source_report(self, since: int = 0) -> list[sqlite3.Row]:
        """Per source of users who joined since `since`: users, buyers and the money they paid.

        A buyer has bought or renewed a subscription. The money is what came in: subscriptions paid by
        card or USDT and wallet top-ups, not what was then spent from a wallet (it would count twice).
        Sources: the ad name, '~ref' for invited users, '~direct' for everyone else."""
        return self._all(
            """
            SELECT CASE WHEN u.source IS NOT NULL THEN u.source
                        WHEN u.referrer_id IS NOT NULL THEN '~ref' ELSE '~direct' END AS src,
                   COUNT(*) AS users,
                   SUM(CASE WHEN EXISTS (SELECT 1 FROM orders o WHERE o.tg_id = u.tg_id
                                         AND o.status = 'approved' AND o.final_price > 0
                                         AND o.kind IN ('new', 'renew')) THEN 1 ELSE 0 END) AS buyers,
                   COALESCE(SUM((SELECT SUM(o.final_price) FROM orders o
                                 WHERE o.tg_id = u.tg_id AND o.status = 'approved'
                                 AND COALESCE(o.pay_method, '') != 'wallet')), 0) AS sales
            FROM users u
            WHERE u.joined_at >= ?
            GROUP BY src
            ORDER BY sales DESC, users DESC
            """,
            (since,),
        )

    def all_user_ids(self) -> list[int]:
        return [row["tg_id"] for row in self._all("SELECT tg_id FROM users WHERE blocked = 0")]

    def mark_blocked(self, tg_id: int) -> None:
        self._run("UPDATE users SET blocked = 1 WHERE tg_id = ?", (tg_id,))

    def take_trial(self, tg_id: int) -> bool:
        """Atomically claim the user's one free trial. False if already used."""
        return self._run("UPDATE users SET trial_used = 1 WHERE tg_id = ? AND trial_used = 0", (tg_id,)).rowcount == 1

    def release_trial(self, tg_id: int) -> None:
        self._run("UPDATE users SET trial_used = 0 WHERE tg_id = ?", (tg_id,))

    # ---- plans -------------------------------------------------------------
    def add_plan(self, title: str, gb: float, days: int, price: int) -> int:
        return self._run(
            "INSERT INTO plans (title, gb, days, price) VALUES (?, ?, ?, ?)", (title, gb, days, price)
        ).lastrowid

    def list_plans(self, active_only: bool = True) -> list[sqlite3.Row]:
        where = "WHERE active = 1" if active_only else ""
        return self._all(f"SELECT * FROM plans {where} ORDER BY price, id")

    def get_plan(self, plan_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM plans WHERE id = ?", (plan_id,))

    def deactivate_plan(self, plan_id: int) -> bool:
        return self._run("UPDATE plans SET active = 0 WHERE id = ?", (plan_id,)).rowcount == 1

    def set_plan_active(self, plan_id: int, active: bool) -> None:
        self._run("UPDATE plans SET active = ? WHERE id = ?", (int(active), plan_id))

    def update_plan(self, plan_id: int, field: str, value: object) -> None:
        if field not in {"title", "gb", "days", "price", "reseller_price"}:
            raise ValueError(f"not a plan field: {field}")
        if field == "reseller_price" and not value:
            value = None  # 0: not sold to resellers
        self._run(f"UPDATE plans SET {field} = ? WHERE id = ?", (value, plan_id))

    # ---- orders ------------------------------------------------------------
    def create_order(
        self,
        tg_id: int,
        plan_id: int,
        kind: str,
        price: int,
        service_id: int | None = None,
        gb: float | None = None,
        days: int | None = None,
    ) -> int:
        return self._run(
            "INSERT INTO orders (tg_id, plan_id, kind, service_id, price, final_price, gb, days, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?)",
            (tg_id, plan_id, kind, service_id, price, price, gb, days, _now()),
        ).lastrowid

    def get_order(self, order_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM orders WHERE id = ?", (order_id,))

    def set_order_discount(self, order_id: int, code: str | None, final_price: int) -> None:
        self._run("UPDATE orders SET discount_code = ?, final_price = ? WHERE id = ?", (code, final_price, order_id))

    def move_order(self, order_id: int, to_status: str, from_statuses: tuple[str, ...]) -> bool:
        """Change status only if the order is in one of from_statuses. Returns True on success."""
        marks = ",".join("?" * len(from_statuses))
        cur = self._run(
            f"UPDATE orders SET status = ? WHERE id = ? AND status IN ({marks})",
            (to_status, order_id, *from_statuses),
        )
        return cur.rowcount == 1

    def set_receipt(self, order_id: int, file_id: str, kind: str) -> bool:
        """Attach a receipt photo and queue the order for the staff. An expired USDT order takes one too
        (the customer paid late or sent another amount)."""
        cur = self._run(
            "UPDATE orders SET receipt_file_id = ?, receipt_kind = ?, status = 'pending'"
            " WHERE id = ? AND status IN ('awaiting_receipt', 'expired')",
            (file_id, kind, order_id),
        )
        return cur.rowcount == 1

    def set_pay_method(self, order_id: int, method: str) -> None:
        self._run("UPDATE orders SET pay_method = ? WHERE id = ?", (method, order_id))

    def finish_order(self, order_id: int, status: str, admin_id: int | None, service_id: int | None = None) -> None:
        self._run(
            "UPDATE orders SET status = ?, decided_at = ?, decided_by = ?, service_id = COALESCE(?, service_id)"
            " WHERE id = ?",
            (status, _now(), admin_id, service_id, order_id),
        )

    def add_receipt_message(self, order_id: int, chat_id: int, message_id: int) -> None:
        self._run(
            "INSERT OR IGNORE INTO receipt_messages (order_id, chat_id, message_id) VALUES (?, ?, ?)",
            (order_id, chat_id, message_id),
        )

    def receipt_messages(self, order_id: int) -> list[sqlite3.Row]:
        return self._all("SELECT chat_id, message_id FROM receipt_messages WHERE order_id = ?", (order_id,))

    def latest_awaiting_receipt(self, tg_id: int, expired_since: int | None = None) -> sqlite3.Row | None:
        """The order a receipt photo is for: one waiting for payment, or a USDT order quoted since
        `expired_since` whose time ran out."""
        return self._one(
            "SELECT * FROM orders WHERE tg_id = ? AND (status = 'awaiting_receipt'"
            " OR (status = 'expired' AND usdt_at >= ?)) ORDER BY id DESC LIMIT 1",
            (tg_id, _now() + 1 if expired_since is None else expired_since),
        )

    # ---- USDT payments -----------------------------------------------------
    def reserved_usdt_amounts(self, since: int, except_order: int = 0) -> set[int]:
        """Amounts given to orders since `since` that no transfer has paid yet: no other order may get them."""
        rows = self._all(
            "SELECT usdt_amount FROM orders WHERE usdt_amount IS NOT NULL AND usdt_tx IS NULL AND usdt_at >= ? AND id != ?",
            (since, except_order),
        )
        return {row["usdt_amount"] for row in rows}

    def set_usdt_quote(self, order_id: int, amount: int) -> bool:
        cur = self._run(
            "UPDATE orders SET pay_method = 'usdt', usdt_amount = ?, usdt_at = ?, status = 'awaiting_receipt'"
            " WHERE id = ? AND status IN ('draft', 'awaiting_receipt') AND usdt_tx IS NULL",
            (amount, _now(), order_id),
        )
        return cur.rowcount == 1

    def usdt_watch_orders(self, since: int) -> list[sqlite3.Row]:
        """Orders that a USDT transfer may still pay: given an amount since `since` and not paid by one yet."""
        return self._all(
            "SELECT * FROM orders WHERE usdt_amount IS NOT NULL AND usdt_tx IS NULL AND usdt_at >= ?"
            " ORDER BY usdt_at DESC, id DESC",
            (since,),
        )

    def overdue_usdt_orders(self, quoted_before: int) -> list[sqlite3.Row]:
        return self._all(
            "SELECT * FROM orders WHERE pay_method = 'usdt' AND status = 'awaiting_receipt' AND usdt_at < ? ORDER BY id",
            (quoted_before,),
        )

    def set_usdt_paid(self, order_id: int, tx_id: str) -> bool:
        return self._run(
            "UPDATE orders SET usdt_tx = ? WHERE id = ? AND usdt_tx IS NULL", (tx_id, order_id)
        ).rowcount == 1

    def usdt_transfer_seen(self, tx_id: str) -> bool:
        return self._one("SELECT 1 FROM usdt_transfers WHERE tx_id = ?", (tx_id,)) is not None

    def add_usdt_transfer(self, tx_id: str, amount: int, sender: str, paid_at: int, order_id: int | None) -> int | None:
        """Record a transfer once. Returns its row id, or None if it was already recorded."""
        cur = self._run(
            "INSERT OR IGNORE INTO usdt_transfers (tx_id, amount, sender, paid_at, order_id, seen_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (tx_id, amount, sender, paid_at, order_id, _now()),
        )
        return cur.lastrowid if cur.rowcount == 1 else None

    def get_usdt_transfer(self, transfer_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM usdt_transfers WHERE id = ?", (transfer_id,))

    def assign_usdt_transfer(self, transfer_id: int, order_id: int) -> bool:
        """Staff say a transfer that matched no order paid this one. Only the first such claim counts."""
        return self._run(
            "UPDATE usdt_transfers SET order_id = ? WHERE id = ? AND order_id IS NULL", (order_id, transfer_id)
        ).rowcount == 1

    def orders_to_remind(self, created_from: int, created_until: int) -> list[sqlite3.Row]:
        """Orders left unfinished: a plan was chosen, or the card number shown, and nothing came after.
        USDT orders are not among them: they get a message of their own when their time runs out."""
        return self._all(
            "SELECT * FROM orders WHERE status IN ('draft', 'awaiting_receipt') AND reminded_at IS NULL"
            " AND kind IN ('new', 'renew') AND COALESCE(pay_method, '') != 'usdt'"
            " AND created_at BETWEEN ? AND ? ORDER BY id",
            (created_from, created_until),
        )

    def set_order_reminded(self, order_id: int, sent: bool) -> None:
        self._run("UPDATE orders SET reminded_at = ? WHERE id = ?", (_now() if sent else 0, order_id))

    def order_reminded_since(self, tg_id: int, since: int) -> bool:
        return self._one("SELECT 1 FROM orders WHERE tg_id = ? AND reminded_at > ? LIMIT 1", (tg_id, since)) is not None

    def has_later_order(self, tg_id: int, order_id: int) -> bool:
        return self._one("SELECT 1 FROM orders WHERE tg_id = ? AND id > ? LIMIT 1", (tg_id, order_id)) is not None

    def is_customer(self, tg_id: int) -> bool:
        """Past the trial: has a subscription (bought, or given by the staff), or a receipt waiting for the staff."""
        return (
            self._one(
                "SELECT 1 FROM orders WHERE tg_id = ? AND status IN ('approved', 'pending', 'processing') LIMIT 1",
                (tg_id,),
            )
            is not None
        )

    def paying_since(self, tg_id: int, since: int) -> bool:
        """Was shown the card number or the USDT amount since `since` and has not sent a receipt yet."""
        return (
            self._one(
                "SELECT 1 FROM orders WHERE tg_id = ? AND status = 'awaiting_receipt' AND created_at >= ? LIMIT 1",
                (tg_id, since),
            )
            is not None
        )

    def pending_orders(self) -> list[sqlite3.Row]:
        return self._all("SELECT * FROM orders WHERE status = 'pending' ORDER BY id")

    def user_orders(self, tg_id: int, limit: int = 10) -> list[sqlite3.Row]:
        return self._all("SELECT * FROM orders WHERE tg_id = ? ORDER BY id DESC LIMIT ?", (tg_id, limit))

    def paid_orders_count(self, tg_id: int) -> int:
        """Subscriptions bought or renewed (topping up the wallet is not one)."""
        row = self._one(
            "SELECT COUNT(*) AS n FROM orders WHERE tg_id = ? AND status = 'approved' AND final_price > 0"
            " AND kind IN ('new', 'renew')",
            (tg_id,),
        )
        return row["n"]

    # ---- wallets -----------------------------------------------------------
    def balance(self, tg_id: int) -> int:
        row = self._one("SELECT balance FROM users WHERE tg_id = ?", (tg_id,))
        return int(row["balance"]) if row is not None else 0

    def _move_balance(
        self, tg_id: int, amount: int, kind: str, order_id: int | None, staff_id: int | None = None, note: str | None = None
    ) -> int | None:
        """Inside a transaction: change a wallet by `amount` and log it. None, and nothing changed, if
        there is no such user or the wallet would go below zero."""
        row = self._one("SELECT balance FROM users WHERE tg_id = ?", (tg_id,))
        if row is None or row["balance"] + amount < 0:
            return None
        balance = row["balance"] + amount
        self._run("UPDATE users SET balance = ? WHERE tg_id = ?", (balance, tg_id))
        self._run(
            "INSERT INTO balance_log (tg_id, amount, kind, order_id, staff_id, note, balance, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (tg_id, amount, kind, order_id, staff_id, note, balance, _now()),
        )
        return balance

    def change_balance(self, tg_id: int, amount: int, staff_id: int, note: str | None = None) -> int | None:
        """A change by the staff (a gift, a correction, money paid back). Returns the new balance, or None
        if there is no such user or the wallet does not hold that much."""
        with self._transaction():
            return self._move_balance(tg_id, amount, "staff", None, staff_id, note)

    def credit_topup(self, order_id: int, staff_id: int | None) -> int | None:
        """Finish a top-up order that is in 'processing': its amount goes into the wallet and the order is
        approved, both or neither. Returns the new balance, or None if it is not such an order."""
        with self._transaction():
            order = self._one("SELECT * FROM orders WHERE id = ? AND kind = 'topup' AND status = 'processing'", (order_id,))
            if order is None:
                return None
            balance = self._move_balance(order["tg_id"], int(order["final_price"]), "topup", order_id)
            if balance is None:
                return None
            self._run(
                "UPDATE orders SET status = 'approved', decided_at = ?, decided_by = ? WHERE id = ?",
                (_now(), staff_id, order_id),
            )
            return balance

    def pay_from_balance(self, order_id: int, tg_id: int) -> bool:
        """Pay an open order of a subscription from its owner's wallet: the price leaves the wallet and the
        order goes to 'processing', both or neither. False if the wallet does not hold the price."""
        with self._transaction():
            order = self._one(
                "SELECT * FROM orders WHERE id = ? AND tg_id = ? AND kind IN ('new', 'renew')"
                " AND status IN ('draft', 'awaiting_receipt') AND final_price > 0",
                (order_id, tg_id),
            )
            if order is None or self._move_balance(tg_id, -int(order["final_price"]), "payment", order_id) is None:
                return False
            self._run("UPDATE orders SET status = 'processing', pay_method = 'wallet' WHERE id = ?", (order_id,))
            return True

    def refund_to_balance(self, order_id: int, staff_id: int | None) -> int | None:
        """Give back what a rejected order took from the wallet, once. Returns the new balance, or None
        if the order is not a rejected one, was not paid from the wallet, or was refunded already."""
        with self._transaction():
            paid = self._one(
                "SELECT COALESCE(SUM(amount), 0) AS total FROM balance_log"
                " WHERE order_id = ? AND kind IN ('payment', 'refund')",
                (order_id,),
            )["total"]
            order = self._one("SELECT * FROM orders WHERE id = ? AND status = 'rejected'", (order_id,))
            if order is None or paid >= 0:
                return None
            return self._move_balance(order["tg_id"], -paid, "refund", order_id, staff_id)

    def balance_entries(self, tg_id: int, limit: int = 5) -> list[sqlite3.Row]:
        return self._all("SELECT * FROM balance_log WHERE tg_id = ? ORDER BY id DESC LIMIT ?", (tg_id, limit))

    # ---- services ----------------------------------------------------------
    def add_service(
        self,
        tg_id: int,
        email: str,
        sub_id: str,
        plan_id: int | None,
        is_trial: bool,
        reseller_id: int | None = None,
        customer: str | None = None,
    ) -> int:
        return self._run(
            "INSERT INTO services (tg_id, email, sub_id, plan_id, is_trial, created_at, reseller_id, customer)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (tg_id, email, sub_id, plan_id, int(is_trial), _now(), reseller_id, customer),
        ).lastrowid

    def get_service(self, service_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM services WHERE id = ?", (service_id,))

    def user_services(self, tg_id: int) -> list[sqlite3.Row]:
        """The user's own subscriptions; not the ones a reseller made for their customers."""
        return self._all(
            "SELECT * FROM services WHERE tg_id = ? AND active = 1 AND reseller_id IS NULL ORDER BY id", (tg_id,)
        )

    def recent_services(self, limit: int) -> list[sqlite3.Row]:
        """The newest active subscriptions, paid ones first."""
        return self._all("SELECT * FROM services WHERE active = 1 ORDER BY is_trial, id DESC LIMIT ?", (limit,))

    def active_services(self) -> list[sqlite3.Row]:
        return self._all("SELECT * FROM services WHERE active = 1 ORDER BY id")

    def trials_to_follow_up(self, created_from: int) -> list[sqlite3.Row]:
        """Trials made since `created_from` whose owner has not had the follow-up message yet."""
        return self._all(
            "SELECT * FROM services WHERE is_trial = 1 AND active = 1 AND reminded_at = 0 AND created_at >= ? ORDER BY id",
            (created_from,),
        )

    def deactivate_service(self, service_id: int) -> None:
        self._run("UPDATE services SET active = 0 WHERE id = ?", (service_id,))

    def set_service_plan(self, service_id: int, plan_id: int) -> None:
        self._run("UPDATE services SET plan_id = ?, reminded_at = 0 WHERE id = ?", (plan_id, service_id))

    def set_reminded(self, service_id: int) -> None:
        self._run("UPDATE services SET reminded_at = ? WHERE id = ?", (_now(), service_id))

    # ---- resellers -----------------------------------------------------------
    def add_reseller(self, tg_id: int, note: str | None, added_by: int) -> None:
        """Make a user a reseller, or one again. A note given replaces the old one."""
        self._run(
            "INSERT INTO resellers (tg_id, note, added_by, created_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(tg_id) DO UPDATE SET active = 1, note = COALESCE(excluded.note, note)",
            (tg_id, note, added_by, _now()),
        )

    def remove_reseller(self, tg_id: int) -> bool:
        return self._run("UPDATE resellers SET active = 0 WHERE tg_id = ? AND active = 1", (tg_id,)).rowcount == 1

    def is_reseller(self, tg_id: int) -> bool:
        return self._one("SELECT 1 FROM resellers WHERE tg_id = ? AND active = 1", (tg_id,)) is not None

    def reseller_ids(self) -> list[int]:
        return [row["tg_id"] for row in self._all("SELECT tg_id FROM resellers WHERE active = 1 ORDER BY tg_id")]

    def list_resellers(self) -> list[sqlite3.Row]:
        """Active resellers with their wallet, live subscriptions and the last 30 days' sales."""
        return self._all(
            """
            SELECT r.tg_id, r.note, u.username, u.first_name, COALESCE(u.balance, 0) AS balance,
                   (SELECT COUNT(*) FROM services s WHERE s.reseller_id = r.tg_id AND s.active = 1) AS services,
                   (SELECT COUNT(*) FROM orders o WHERE o.tg_id = r.tg_id AND o.status = 'approved'
                    AND o.kind IN ('resell', 'resell_renew') AND o.decided_at >= ?) AS sold_30d,
                   (SELECT COALESCE(SUM(o.final_price), 0) FROM orders o WHERE o.tg_id = r.tg_id
                    AND o.status = 'approved' AND o.kind IN ('resell', 'resell_renew') AND o.decided_at >= ?) AS spent_30d
            FROM resellers r LEFT JOIN users u ON u.tg_id = r.tg_id
            WHERE r.active = 1
            ORDER BY spent_30d DESC, r.tg_id
            """,
            (_now() - 30 * 86400, _now() - 30 * 86400),
        )

    def add_reseller_request(self, tg_id: int, note: str) -> int | None:
        """A user asks to become a reseller. None if they have a request waiting already."""
        with self._transaction():
            if self.pending_reseller_request(tg_id) is not None:
                return None
            return self._run(
                "INSERT INTO reseller_requests (tg_id, note, created_at) VALUES (?, ?, ?)", (tg_id, note, _now())
            ).lastrowid

    def get_reseller_request(self, request_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM reseller_requests WHERE id = ?", (request_id,))

    def pending_reseller_request(self, tg_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM reseller_requests WHERE tg_id = ? AND status = 'pending'", (tg_id,))

    def last_rejection(self, tg_id: int) -> int:
        """When the user's latest rejected request was turned down (unix seconds), 0 if never."""
        row = self._one(
            "SELECT MAX(decided_at) AS at FROM reseller_requests WHERE tg_id = ? AND status = 'rejected'", (tg_id,)
        )
        return int(row["at"] or 0)

    def pending_reseller_requests(self) -> list[sqlite3.Row]:
        return self._all("SELECT * FROM reseller_requests WHERE status = 'pending' ORDER BY id")

    def decide_reseller_request(self, request_id: int, approve: bool, admin_id: int) -> bool:
        """Approve or reject a waiting request, once: False if it was decided already. Approving makes the
        user a reseller in the same step."""
        with self._transaction():
            request = self._one("SELECT * FROM reseller_requests WHERE id = ? AND status = 'pending'", (request_id,))
            if request is None:
                return False
            self._run(
                "UPDATE reseller_requests SET status = ?, decided_by = ?, decided_at = ? WHERE id = ?",
                ("approved" if approve else "rejected", admin_id, _now(), request_id),
            )
            if approve:
                self.add_reseller(request["tg_id"], (request["note"] or "")[:100] or None, admin_id)
            return True

    def reseller_plans(self) -> list[sqlite3.Row]:
        """Active plans with a reseller price."""
        return self._all("SELECT * FROM plans WHERE active = 1 AND reseller_price IS NOT NULL ORDER BY reseller_price, id")

    def reseller_services(self, reseller_id: int, offset: int = 0, limit: int = 10, query: str = "") -> list[sqlite3.Row]:
        """A reseller's live subscriptions, newest first; with `query`, those whose customer name holds it."""
        return self._all(
            "SELECT * FROM services WHERE reseller_id = ? AND active = 1 AND instr(lower(customer), lower(?)) > 0"
            " ORDER BY id DESC LIMIT ? OFFSET ?",
            (reseller_id, query, limit, offset),
        )

    def reseller_service_count(self, reseller_id: int) -> int:
        return self._one(
            "SELECT COUNT(*) AS n FROM services WHERE reseller_id = ? AND active = 1", (reseller_id,)
        )["n"]

    def reseller_stats(self, reseller_id: int) -> dict[str, int]:
        def sales(since: int) -> sqlite3.Row:
            return self._one(
                "SELECT COUNT(*) AS n, COALESCE(SUM(final_price), 0) AS spent FROM orders WHERE tg_id = ?"
                " AND status = 'approved' AND kind IN ('resell', 'resell_renew') AND decided_at >= ?",
                (reseller_id, since),
            )

        month, total = sales(_now() - 30 * 86400), sales(0)
        return {
            "services": self.reseller_service_count(reseller_id),
            "sold_30d": month["n"],
            "spent_30d": month["spent"],
            "sold": total["n"],
            "spent": total["spent"],
        }

    def start_resale(
        self, reseller_id: int, plan: sqlite3.Row, kind: str, service_id: int | None = None
    ) -> int | None:
        """Open an order of a reseller ('resell' or 'resell_renew') at the plan's reseller price and pay it
        from their wallet: both or neither. Returns the order id, or None if the wallet does not hold the price."""
        price = int(plan["reseller_price"])
        try:
            with self._transaction():
                order_id = self._run(
                    "INSERT INTO orders (tg_id, plan_id, kind, service_id, price, final_price, gb, days, status,"
                    " pay_method, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'processing', 'wallet', ?)",
                    (reseller_id, plan["id"], kind, service_id, price, price, float(plan["gb"]), int(plan["days"]), _now()),
                ).lastrowid
                if price > 0 and self._move_balance(reseller_id, -price, "payment", order_id) is None:
                    raise _Short  # rolls the order back too
        except _Short:
            return None
        return order_id

    def last_resale(self, service_id: int) -> sqlite3.Row | None:
        """The last order that bought or renewed a reseller's subscription."""
        return self._one(
            "SELECT * FROM orders WHERE service_id = ? AND status = 'approved' AND kind IN ('resell', 'resell_renew')"
            " ORDER BY id DESC LIMIT 1",
            (service_id,),
        )

    def close_resale(self, service_id: int, reseller_id: int, refund: int) -> int | None:
        """A reseller deleted a subscription of theirs: it stops being theirs, and `refund` goes back into their
        wallet, both or neither and once. Returns the wallet after it, or None if it was not theirs or is gone."""
        with self._transaction():
            closed = self._run(
                "UPDATE services SET active = 0 WHERE id = ? AND reseller_id = ? AND active = 1", (service_id, reseller_id)
            ).rowcount
            if closed != 1:
                return None
            if refund <= 0:
                return self.balance(reseller_id)
            last = self.last_resale(service_id)
            balance = self._move_balance(
                reseller_id, refund, "refund", last["id"] if last else None, note=f"deleted subscription {service_id}"
            )
            if balance is None:
                raise RuntimeError("reseller's wallet is missing")
            return balance

    # ---- discount codes ----------------------------------------------------
    def add_code(
        self,
        code: str,
        percent: int,
        max_uses: int = 0,
        expires_at: int | None = None,
        owner_id: int | None = None,
    ) -> bool:
        cur = self._run(
            "INSERT OR IGNORE INTO discount_codes (code, percent, max_uses, expires_at, owner_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (code.upper(), percent, max_uses, expires_at, owner_id, _now()),
        )
        return cur.rowcount == 1

    def get_code(self, code: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM discount_codes WHERE code = ?", (code.upper(),))

    def list_codes(self) -> list[sqlite3.Row]:
        return self._all("SELECT * FROM discount_codes WHERE active = 1 AND owner_id IS NULL ORDER BY created_at DESC")

    def disable_code(self, code: str) -> bool:
        return self._run("UPDATE discount_codes SET active = 0 WHERE code = ?", (code.upper(),)).rowcount == 1

    def code_used_by(self, code: str, tg_id: int) -> bool:
        return self._one("SELECT 1 FROM discount_uses WHERE code = ? AND tg_id = ?", (code.upper(), tg_id)) is not None

    def record_code_use(self, code: str, tg_id: int, order_id: int) -> None:
        cur = self._run(
            "INSERT OR IGNORE INTO discount_uses (code, tg_id, order_id, used_at) VALUES (?, ?, ?, ?)",
            (code.upper(), tg_id, order_id, _now()),
        )
        if cur.rowcount == 1:
            self._run("UPDATE discount_codes SET used = used + 1 WHERE code = ?", (code.upper(),))

    def _personal_code(self, tg_id: int, prefix: str) -> sqlite3.Row | None:
        return self._one(
            "SELECT * FROM discount_codes WHERE owner_id = ? AND code LIKE ? AND active = 1 AND used < max_uses"
            " AND (expires_at IS NULL OR expires_at > ?) ORDER BY created_at DESC LIMIT 1",
            (tg_id, prefix + "%", _now()),
        )

    def renewal_code(self, tg_id: int) -> sqlite3.Row | None:
        """The user's unused, unexpired renewal discount code (personal codes starting with T)."""
        return self._personal_code(tg_id, "T")

    def welcome_code(self, tg_id: int) -> sqlite3.Row | None:
        """The user's unused, unexpired first-purchase discount code (personal codes starting with W)."""
        return self._personal_code(tg_id, "W")

    def welcome_code_stats(self) -> tuple[int, int]:
        """(first-purchase codes given, how many of them were used)."""
        row = self._one(
            "SELECT COUNT(*) AS made, COALESCE(SUM(used > 0), 0) AS used FROM discount_codes"
            " WHERE owner_id IS NOT NULL AND code LIKE 'W%'"
        )
        return row["made"], row["used"]

    def user_reward_codes(self, tg_id: int) -> list[sqlite3.Row]:
        return self._all(
            "SELECT * FROM discount_codes WHERE owner_id = ? AND active = 1 AND used < max_uses ORDER BY created_at",
            (tg_id,),
        )

    # ---- referrals ---------------------------------------------------------
    def add_referral(self, referrer_id: int, referred_id: int) -> bool:
        if referrer_id == referred_id or self.get_user(referrer_id) is None:
            return False
        cur = self._run(
            "INSERT OR IGNORE INTO referrals (referred_id, referrer_id, created_at) VALUES (?, ?, ?)",
            (referred_id, referrer_id, _now()),
        )
        if cur.rowcount == 1:
            self._run("UPDATE users SET referrer_id = ? WHERE tg_id = ?", (referrer_id, referred_id))
            return True
        return False

    def claim_referral_reward(self, referred_id: int) -> int | None:
        """Mark the referral of referred_id as rewarded; return the referrer id, or None if nothing to reward."""
        row = self._one("SELECT referrer_id FROM referrals WHERE referred_id = ? AND rewarded = 0", (referred_id,))
        if row is None:
            return None
        cur = self._run("UPDATE referrals SET rewarded = 1 WHERE referred_id = ? AND rewarded = 0", (referred_id,))
        return row["referrer_id"] if cur.rowcount == 1 else None

    def referral_stats(self, referrer_id: int) -> tuple[int, int]:
        row = self._one(
            "SELECT COUNT(*) AS joined, COALESCE(SUM(rewarded), 0) AS bought FROM referrals WHERE referrer_id = ?",
            (referrer_id,),
        )
        return row["joined"], row["bought"]

    # ---- settings ----------------------------------------------------------
    def get_setting(self, key: str) -> sqlite3.Row | None:
        return self._one("SELECT value, updated_at FROM settings WHERE key = ?", (key,))

    def set_setting(self, key: str, value: str | None) -> None:
        if value is None:
            self._run("DELETE FROM settings WHERE key = ?", (key,))
        else:
            self._run(
                "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)", (key, value, _now())
            )

    # ---- stats -------------------------------------------------------------
    def stats(self) -> dict[str, int]:
        day_start = _now() - _now() % 86400
        month_start = _now() - 30 * 86400
        usdt = self._one(
            "SELECT COUNT(*) AS n, COALESCE(SUM(t.amount), 0) AS micro FROM usdt_transfers t"
            " JOIN orders o ON o.id = t.order_id WHERE o.status = 'approved' AND o.decided_at >= ?",
            (month_start,),
        )
        return {
            "users": self._one("SELECT COUNT(*) AS n FROM users")["n"],
            "services": self._one("SELECT COUNT(*) AS n FROM services WHERE active = 1 AND is_trial = 0")["n"],
            "customers": self._one(
                "SELECT COUNT(DISTINCT tg_id) AS n FROM services WHERE active = 1 AND is_trial = 0"
            )["n"],
            "trials": self._one("SELECT COUNT(*) AS n FROM services WHERE is_trial = 1")["n"],
            "pending": self._one("SELECT COUNT(*) AS n FROM orders WHERE status = 'pending'")["n"],
            # money that came in: paid by card or USDT, top-ups too; not what was spent from a wallet
            "sales_today": self._one(
                "SELECT COALESCE(SUM(final_price), 0) AS n FROM orders WHERE status = 'approved' AND decided_at >= ?"
                " AND COALESCE(pay_method, '') != 'wallet'",
                (day_start,),
            )["n"],
            "sales_30d": self._one(
                "SELECT COALESCE(SUM(final_price), 0) AS n FROM orders WHERE status = 'approved' AND decided_at >= ?"
                " AND COALESCE(pay_method, '') != 'wallet'",
                (month_start,),
            )["n"],
            "orders_30d": self._one(
                "SELECT COUNT(*) AS n FROM orders WHERE status = 'approved' AND decided_at >= ?"
                " AND kind IN ('new', 'renew')",
                (month_start,),
            )["n"],
            "topups_30d": self._one(
                "SELECT COALESCE(SUM(final_price), 0) AS n FROM orders WHERE status = 'approved' AND decided_at >= ?"
                " AND kind = 'topup'",
                (month_start,),
            )["n"],
            "wallets": self._one("SELECT COALESCE(SUM(balance), 0) AS n FROM users")["n"],
            "manual_30d": self._one(
                "SELECT COUNT(*) AS n FROM orders WHERE status = 'approved' AND decided_at >= ?"
                " AND kind IN ('manual', 'manual_renew')",
                (month_start,),
            )["n"],
            "usdt_30d": usdt["n"],
            "usdt_micro_30d": usdt["micro"],
        }
