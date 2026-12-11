"""Minimal async client for the 3x-ui v3 REST API (Bearer API token)."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx


class PanelError(Exception):
    pass


# Settable fields of a stored client (what /clients/get returns under "client"). The panel's update
# gives each of them the value it is sent, so one left out is reset: they all go with every update.
KEPT_ON_UPDATE = (
    "subId", "flow", "group", "adTag", "comment", "tgId", "enable", "totalGB", "expiryTime", "limitIp",
    "limitHwid", "reset", "resetDay", "resetWeekday", "resetMax", "trafficReset", "trafficResetDay",
)


class Panel:
    def __init__(self, base_url: str, token: str, verify_tls: bool = False, transport: httpx.AsyncBaseTransport | None = None):
        # base_url includes the panel's web base path and ends with "/", e.g. https://127.0.0.1:25618/abc123/
        self.base_url = base_url if base_url.endswith("/") else base_url + "/"
        self._client = httpx.AsyncClient(
            verify=verify_tls,
            timeout=httpx.Timeout(20.0),
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            transport=transport,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _call(self, method: str, path: str, payload: Any = None) -> Any:
        url = self.base_url + path
        try:
            response = await self._client.request(method, url, json=payload)
        except httpx.HTTPError as exc:
            raise PanelError(f"panel unreachable: {exc}") from exc
        if response.status_code in (401, 403):
            raise PanelError("panel rejected the API token (check PANEL_TOKEN and its Admin scope)")
        if response.status_code == 404:
            raise PanelError(f"not found: {path} (check PANEL_URL and the web base path)")
        if response.status_code >= 400:
            raise PanelError(f"panel HTTP {response.status_code}: {response.text[:200]}")
        try:
            data = response.json()
        except ValueError as exc:
            raise PanelError(f"panel returned non-JSON: {response.text[:200]}") from exc
        if not isinstance(data, dict) or not data.get("success", False):
            message = data.get("msg") if isinstance(data, dict) else data
            raise PanelError(f"panel error: {message}")
        return data.get("obj")

    @staticmethod
    def _email(email: str) -> str:
        return quote(email, safe="")

    async def list_inbounds(self) -> list[dict]:
        return await self._call("GET", "panel/api/inbounds/list") or []

    async def add_client(self, client: dict, inbound_ids: list[int] | tuple[int, ...]) -> Any:
        return await self._call("POST", "panel/api/clients/add", {"client": client, "inboundIds": list(inbound_ids)})

    async def get_client(self, email: str) -> dict:
        obj = await self._call("GET", f"panel/api/clients/get/{self._email(email)}")
        if isinstance(obj, dict) and isinstance(obj.get("client"), dict):
            return dict(obj["client"])
        if isinstance(obj, dict):
            return dict(obj)
        raise PanelError(f"unexpected client payload for {email}")

    async def update_client(self, email: str, changes: dict, record: dict | None = None) -> Any:
        """Change some fields of a client and keep the rest.

        The update endpoint is not a partial update: a settable field left out is reset (enable to
        false, totalGB and expiryTime to 0), so the stored record (`record`, or read from the panel)
        goes back with the changes. Its "id" is a row number; the update reads "id" as the VLESS UUID,
        which the record holds under "uuid". Fields of other JSON types there (reverse, allowedIPs)
        stay out, and the panel keeps those when they are left out."""
        if record is None:
            record = await self.get_client(email)
        payload = {key: record[key] for key in KEPT_ON_UPDATE if key in record}
        if record.get("uuid"):
            payload["id"] = record["uuid"]
        payload.update(changes)
        payload["email"] = email
        return await self._call("POST", f"panel/api/clients/update/{self._email(email)}", payload)

    async def traffic(self, email: str) -> dict:
        obj = await self._call("GET", f"panel/api/clients/traffic/{self._email(email)}")
        if not isinstance(obj, dict):
            raise PanelError(f"no traffic record for {email}")
        return obj

    async def delete_client(self, email: str) -> Any:
        """Remove a client from the panel completely (record, inbounds and traffic)."""
        return await self._call("POST", f"panel/api/clients/del/{self._email(email)}")

    async def reset_traffic(self, email: str) -> Any:
        return await self._call("POST", f"panel/api/clients/resetTraffic/{self._email(email)}")
