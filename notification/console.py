from __future__ import annotations

from domain.models import NotificationEvent

from .formatter import format_text


class ConsoleNotifier:
    name = "console"

    def send(self, event: NotificationEvent) -> bool:
        print("\n" + format_text(event) + "\n")
        return True

