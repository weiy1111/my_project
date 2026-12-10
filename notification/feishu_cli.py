from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Any, Callable

from domain.models import NotificationEvent

from .formatter import format_text


class FeishuCliNotifier:
    """Send a notification through lark-cli using the configured app bot."""

    name = "feishu-cli"

    def __init__(
        self,
        chat_id: str,
        profile: str,
        executable: str = "lark-cli",
        timeout: float = 20.0,
        runner: Callable[..., Any] = subprocess.run,
    ) -> None:
        if not re.fullmatch(r"oc_[A-Za-z0-9]+", chat_id or ""):
            raise ValueError("FEISHU_CHAT_ID must be an oc_xxx group chat ID")
        if not profile:
            raise ValueError("FEISHU_CLI_PROFILE is empty")
        self.chat_id = chat_id
        self.profile = profile
        self.executable = executable
        self.timeout = max(1.0, float(timeout))
        self.runner = runner

    def send(self, event: NotificationEvent) -> bool:
        return self.send_text(format_text(event), event.event_id)

    def send_text(self, text: str, event_id: str) -> bool:
        """Send an already formatted text message through the bot."""
        command = [
            self.executable,
            "--profile",
            self.profile,
            "im",
            "+messages-send",
            "--as",
            "bot",
            "--chat-id",
            self.chat_id,
            "--text",
            text,
            "--idempotency-key",
            event_id[:50],
        ]
        env = os.environ.copy()
        env.update({
            "LARKSUITE_CLI_NO_UPDATE_NOTIFIER": "1",
            "LARKSUITE_CLI_NO_SKILLS_NOTIFIER": "1",
        })
        completed = self.runner(
            command,
            capture_output=True,
            text=True,
            timeout=self.timeout,
            check=False,
            env=env,
        )
        if completed.returncode != 0:
            raise RuntimeError(f"lark-cli send failed: {(completed.stderr or completed.stdout).strip()}")
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError("lark-cli returned invalid JSON") from exc
        if payload.get("ok") is not True:
            raise RuntimeError(f"lark-cli send was not successful: {payload.get('error', payload)}")
        return True
