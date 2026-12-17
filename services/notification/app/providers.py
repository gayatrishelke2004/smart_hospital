"""Mock SMS / email / pager providers (no real messages are sent).

MOCK_FAILURE_RATE (0..1) makes providers fail randomly so retry and dead-lettering can be
demonstrated. Messages are kept in memory (SENT) and logged without contact details.
"""
from __future__ import annotations

import os
import random
import uuid

from shcommon.logging import get_logger, log_event

log = get_logger("provider")
SENT: list[dict] = []


class ProviderError(Exception):
    pass


class MockProvider:
    def __init__(self, channel: str):
        self.channel = channel

    def send(self, address: str, subject: str, body: str) -> str:
        rate = float(os.environ.get("MOCK_FAILURE_RATE", "0"))
        if rate and random.random() < rate:
            raise ProviderError(f"mock {self.channel} provider unavailable")
        ref = f"{self.channel.upper()}-{uuid.uuid4().hex[:10]}"
        SENT.append({"channel": self.channel, "address": address, "subject": subject, "body": body, "ref": ref})
        log_event(log, "notification.provider_accepted", channel=self.channel, resource_id=ref)
        return ref


PROVIDERS = {c: MockProvider(c) for c in ("sms", "email", "pager")}
