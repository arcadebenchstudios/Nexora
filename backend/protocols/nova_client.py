"""Async client for the Aurora NOVA plugin REST API (default port 9999).

Endpoints verified against hudsonbrendon/xbox360-nova:
- POST /authenticate (form: username, password) -> {token}
- GET  /title
- POST /title/launch (form: exec, path, type)
- GET  /temperature
- GET  /memory
- GET  /system
- GET  /smc
- GET  /profile
- GET  /dashlaunch
- GET  /plugin
- GET  /systemlink/bandwidth
- POST /thread/state (form: suspend=1|0)
- GET  /screencapture/meta
- GET  /screencapture/meta/list
"""
from __future__ import annotations

from typing import Any

import httpx


class NovaError(Exception):
    pass


class NovaAuthError(NovaError):
    pass


class NovaClient:
    """Talks to Aurora's NOVA REST API over HTTP with JWT authentication."""

    def __init__(
        self,
        host: str,
        port: int = 9999,
        username: str = "xboxhttp",
        password: str = "xboxhttp",
        timeout: float = 5.0,
    ) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.timeout = timeout
        self._base = f"http://{host}:{port}"
        self._token: str | None = None

    async def authenticate(self) -> str:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.post(
                    f"{self._base}/authenticate",
                    data={"username": self.username, "password": self.password},
                )
            except httpx.HTTPError as err:
                raise NovaError(f"Could not reach Aurora NOVA on {self.host}:{self.port}: {err}") from err
            if resp.status_code == 401:
                raise NovaAuthError("Invalid Aurora NOVA credentials")
            if resp.status_code >= 400:
                raise NovaError(f"NOVA auth HTTP {resp.status_code}")
            payload = resp.json()
            token = payload.get("token")
            if not token:
                raise NovaAuthError("NOVA response did not include JWT token")
            self._token = token
            return token

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        if not self._token:
            await self.authenticate()
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for attempt in range(2):
                headers = dict(kwargs.pop("headers", None) or {})
                headers["Authorization"] = f"Bearer {self._token}"
                try:
                    resp = await client.request(method, f"{self._base}{path}", headers=headers, **kwargs)
                except httpx.HTTPError as err:
                    raise NovaError(f"NOVA request {path} failed: {err}") from err
                if resp.status_code == 401 and attempt == 0:
                    await self.authenticate()
                    continue
                if resp.status_code == 204:
                    return None
                if resp.status_code == 404:
                    return None
                if resp.status_code >= 400:
                    raise NovaError(f"NOVA {path} returned HTTP {resp.status_code}")
                ctype = resp.headers.get("content-type", "")
                if "application/json" in ctype:
                    return resp.json()
                return resp.content
        return None

    async def get_title(self) -> dict[str, Any] | None:
        return await self._request("GET", "/title")

    async def get_temperature(self) -> dict[str, Any] | None:
        return await self._request("GET", "/temperature")

    async def get_memory(self) -> dict[str, Any] | None:
        return await self._request("GET", "/memory")

    async def get_system(self) -> dict[str, Any] | None:
        return await self._request("GET", "/system")

    async def get_smc(self) -> dict[str, Any] | None:
        return await self._request("GET", "/smc")

    async def get_profile(self) -> list[dict[str, Any]] | None:
        return await self._request("GET", "/profile")

    async def get_dashlaunch(self) -> dict[str, Any] | None:
        return await self._request("GET", "/dashlaunch")

    async def get_plugin(self) -> dict[str, Any] | None:
        return await self._request("GET", "/plugin")

    async def get_bandwidth(self) -> dict[str, Any] | None:
        return await self._request("GET", "/systemlink/bandwidth")

    async def set_thread_state(self, suspend: bool) -> None:
        await self._request("POST", "/thread/state", data={"suspend": "1" if suspend else "0"})

    async def launch_title(self, executable: str, path: str, title_type: int = 0) -> None:
        """Launch a game/app through Aurora NOVA.

        executable: e.g. 'default.xex'
        path: Aurora drive path, e.g. 'Hdd1:\\Games\\MyGame'
        title_type: 0=xex, 1=xbe, 2=xex container, 3=xbe container, 4=XNA
        """
        await self._request(
            "POST",
            "/title/launch",
            data={"exec": executable, "path": path, "type": str(title_type)},
        )

    async def take_screencapture(self) -> dict[str, Any] | None:
        return await self._request("GET", "/screencapture/meta")

    async def list_screencaptures(self) -> list[dict[str, Any]] | None:
        return await self._request("GET", "/screencapture/meta/list")

    async def collect_snapshot(self) -> dict[str, Any]:
        """Collect system telemetry snapshot, gracefully tolerating missing endpoints."""
        snap: dict[str, Any] = {"available": False}
        await self.authenticate()
        snap["available"] = True
        for key, fn in (
            ("system", self.get_system),
            ("temperature", self.get_temperature),
            ("memory", self.get_memory),
            ("title", self.get_title),
            ("smc", self.get_smc),
            ("plugin", self.get_plugin),
            ("dashlaunch", self.get_dashlaunch),
            ("profiles", self.get_profile),
            ("bandwidth", self.get_bandwidth),
        ):
            try:
                snap[key] = await fn()
            except Exception as err:
                snap[f"{key}_error"] = str(err)
        return snap
