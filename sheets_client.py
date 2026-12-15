from __future__ import annotations

from typing import Any

import requests


class GatewayError(RuntimeError):
    """Ошибка связи с Apps Script или ответ прикладного уровня."""


class SheetsClient:
    def __init__(self, url: str, secret: str, timeout: float = 15.0) -> None:
        self.url = url
        self.secret = secret
        self.timeout = timeout

    def _request(self, action: str, **data: Any) -> Any:
        payload = {"secret": self.secret, "action": action, **data}
        try:
            response = requests.post(
                self.url,
                json=payload,
                timeout=self.timeout,
                allow_redirects=True,
            )
            response.raise_for_status()
            body = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise GatewayError("Шлюз Google Sheets временно недоступен") from exc
        if not isinstance(body, dict) or not body.get("ok"):
            message = body.get("error", "Некорректный ответ шлюза") if isinstance(body, dict) else "Некорректный ответ шлюза"
            raise GatewayError(str(message))
        return body.get("data")

    def get_settings(self) -> dict[str, str]:
        settings = self._request("get_settings")
        if not isinstance(settings, dict) or "target_peer_id" not in settings:
            raise GatewayError("Нет настроек беседы")
        return settings

    def get_events(self) -> list[dict[str, Any]]:
        return list(self._request("get_events") or [])

    def get_quotes(self) -> list[dict[str, Any]]:
        return list(self._request("get_quotes") or [])

    def get_jokes(self) -> list[dict[str, Any]]:
        return list(self._request("get_jokes") or [])

    def add_event(
        self,
        name: str,
        date: str,
        peer_id: int,
        author: int,
        repeat: str = "разово",
        message: str = "",
        event_id: str = "",
    ) -> dict[str, Any]:
        result = self._request(
            "add_event",
            name=name,
            date=date,
            peer_id=peer_id,
            author=author,
            repeat=repeat,
            message=message,
            event_id=event_id,
        )
        return dict(result or {})
