"""USDT on the TRON network (TRC20): wallet address checks, amounts, and incoming payments read from TronGrid."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import httpx

USDT_CONTRACT = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"  # Tether USD on TRON; look-alike tokens use other contracts
USDT_DECIMALS = 6
MICRO = 10**USDT_DECIMALS  # amounts are kept as whole micro-USDT, as on the chain
CENT = MICRO // 100
TRONGRID_URL = "https://api.trongrid.io"
_BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


class TronError(Exception):
    pass


def is_tron_address(address: str) -> bool:
    """A TRON account address: base58check of 0x41 and 20 bytes, so 34 characters starting with T.

    The checksum catches a mistyped or half-copied address before customers are sent to it."""
    if len(address) != 34 or not address.startswith("T"):
        return False
    number = 0
    for char in address:
        digit = _BASE58.find(char)
        if digit < 0:
            return False
        number = number * 58 + digit
    try:
        raw = number.to_bytes(25, "big")
    except OverflowError:
        return False
    payload, checksum = raw[:21], raw[21:]
    return payload[0] == 0x41 and hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4] == checksum


def usdt_for_toman(toman: int, rate: int) -> int:
    """The price in micro-USDT at `rate` Toman per USDT, rounded up to a whole cent."""
    cents = max(1, -(-toman * 100 // rate))
    return cents * CENT


def usdt_text(micro: int) -> str:
    """1240000 -> '1.24', 1234567 -> '1.234567': at least two decimals, Latin digits so it can be pasted."""
    whole, fraction = divmod(micro, MICRO)
    return f"{whole}.{f'{fraction:06d}'.rstrip('0').ljust(2, '0')}"


def tronscan_link(tx_id: str) -> str:
    return f"https://tronscan.org/#/transaction/{tx_id}"


@dataclass(frozen=True)
class Transfer:
    tx_id: str
    amount: int  # micro-USDT
    sender: str
    paid_at: int  # block time, unix milliseconds


def _parse(item: object, address: str) -> Transfer | None:
    """One entry of TronGrid's TRC20 list, if it is a real USDT payment to `address`."""
    if not isinstance(item, dict):
        return None
    info = item.get("token_info") or {}
    if info.get("address") != USDT_CONTRACT or item.get("to") != address:
        return None
    if item.get("type", "Transfer") != "Transfer":
        return None
    try:
        if int(info.get("decimals", USDT_DECIMALS)) != USDT_DECIMALS:
            return None
        transfer = Transfer(
            tx_id=str(item["transaction_id"]),
            amount=int(item["value"]),
            sender=str(item.get("from") or ""),
            paid_at=int(item["block_timestamp"]),
        )
    except (KeyError, TypeError, ValueError):
        return None
    return transfer if transfer.amount > 0 and transfer.tx_id else None


class Tron:
    """Reads the USDT payments that reached one wallet, from TronGrid (a free public TRON API)."""

    def __init__(self, api_key: str = "", base_url: str = TRONGRID_URL, transport: httpx.AsyncBaseTransport | None = None):
        headers = {"Accept": "application/json"}
        if api_key:
            headers["TRON-PRO-API-KEY"] = api_key
        self._client = httpx.AsyncClient(
            base_url=base_url, headers=headers, timeout=httpx.Timeout(20.0), transport=transport
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def incoming_usdt(self, address: str, since_ms: int, max_pages: int = 10) -> list[Transfer]:
        """Confirmed USDT transfers to `address` since `since_ms`, oldest first.

        Only transfers in solidified blocks are listed, so they can no longer be reversed. Pages are read
        newest first, so with more than max_pages * 200 transfers it is the oldest that are left out."""
        params = {
            "only_confirmed": "true",
            "only_to": "true",
            "contract_address": USDT_CONTRACT,
            "min_timestamp": str(max(0, since_ms)),
            "order_by": "block_timestamp,desc",
            "limit": "200",
        }
        transfers: list[Transfer] = []
        for _ in range(max_pages):
            try:
                response = await self._client.get(f"/v1/accounts/{address}/transactions/trc20", params=params)
            except httpx.HTTPError as exc:
                raise TronError(f"TronGrid unreachable: {exc.__class__.__name__}: {exc}") from exc
            if response.status_code != 200:
                raise TronError(f"TronGrid answered HTTP {response.status_code}: {response.text[:200]}")
            try:
                body = response.json()
            except ValueError as exc:
                raise TronError("TronGrid sent something that is not JSON") from exc
            if not isinstance(body, dict) or not body.get("success", True):
                raise TronError(f"TronGrid error: {str(body)[:200]}")
            for item in body.get("data") or []:
                transfer = _parse(item, address)
                if transfer is not None:
                    transfers.append(transfer)
            fingerprint = (body.get("meta") or {}).get("fingerprint")
            if not fingerprint:
                break
            params["fingerprint"] = fingerprint
        transfers.reverse()
        return transfers
