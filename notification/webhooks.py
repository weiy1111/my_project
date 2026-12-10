from __future__ import annotations

from typing import Any

import requests

from domain.models import NotificationEvent

from .formatter import format_text


class WebhookNotifier:
    name = "webhook"

    def __init__(self, url: str, timeout: float = 8.0, session: requests.Session | None = None) -> None:
        if not url:
            raise ValueError("webhook URL is empty")
        self.url = url
        self.timeout = timeout
        self.session = session or requests.Session()

    def _post(self, payload: dict[str, Any]) -> bool:
        response = self.session.post(self.url, json=payload, timeout=self.timeout)
        response.raise_for_status()
        return True


class FeishuNotifier(WebhookNotifier):
    name = "feishu"

    def send(self, event: NotificationEvent) -> bool:
        return self._post({"msg_type": "text", "content": {"text": format_text(event)}})

    def send_text(self, text: str, event_id: str) -> bool:
        return self._post({"msg_type": "text", "content": {"text": text}})


class WeComNotifier(WebhookNotifier):
    name = "wecom"

    def send(self, event: NotificationEvent) -> bool:
        return self._post({"msgtype": "text", "text": {"content": format_text(event)}})


class DingTalkNotifier(WebhookNotifier):
    name = "dingtalk"

    def send(self, event: NotificationEvent) -> bool:
        return self._post({"msgtype": "text", "text": {"content": format_text(event)}})
