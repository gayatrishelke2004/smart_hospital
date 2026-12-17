"""Message bus abstraction with three back-ends.

  ServiceBusBus  - Azure Service Bus topics/subscriptions (managed identity), production
  RedisStreamBus - Redis Streams + consumer groups, for local docker-compose
  InMemoryBus    - unit and integration tests

All give at-least-once delivery, a delivery count, retry, and a dead-letter queue.
A handler raising PoisonMessageError is dead-lettered immediately; any other exception is
retried until max_delivery_count, then dead-lettered.
"""
from __future__ import annotations

import json
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

from .config import Settings, get_settings
from .errors import PoisonMessageError
from .logging import get_logger, log_event

log = get_logger("bus")
Handler = Callable[[str, int], None]           # (raw_body, delivery_count)
DeadLetterHook = Callable[[str, str, str, str], None]  # (topic, subscription, raw_body, reason)


class EventBus:
    def __init__(self, max_delivery_count: int = 5):
        self.max_delivery_count = max_delivery_count
        self.on_dead_letter: DeadLetterHook | None = None

    def publish(self, topic: str, envelope: dict[str, Any]) -> None:
        raise NotImplementedError

    def poll(self, topic: str, subscription: str, handler: Handler, max_messages: int = 10) -> int:
        """Process up to max_messages; returns how many were received."""
        raise NotImplementedError

    def replay_dead_letters(self, topic: str, subscription: str) -> int:
        raise NotImplementedError

    def ping(self) -> None:
        return None

    def run_subscription(self, topic: str, subscription: str, handler: Handler, stop: threading.Event) -> None:
        log_event(log, "bus.subscription.started", topic=topic, consumer=subscription)
        while not stop.is_set():
            try:
                if self.poll(topic, subscription, handler) == 0:
                    stop.wait(0.5)
            except Exception:
                log.exception("subscription loop error", extra={"event": "bus.loop_error", "topic": topic})
                stop.wait(2.0)

    def _dead_letter(self, topic: str, sub: str, raw: str, reason: str) -> None:
        log_event(log, "event.dead_lettered", level=40, topic=topic, consumer=sub, reason=reason,
                  error_code="EVENT_DEAD_LETTER")
        if self.on_dead_letter:
            try:
                self.on_dead_letter(topic, sub, raw, reason)
            except Exception:
                log.exception("dead-letter hook failed")


class InMemoryBus(EventBus):
    def __init__(self, max_delivery_count: int = 5):
        super().__init__(max_delivery_count)
        self.subs: dict[str, set[str]] = {}
        self.queues: dict[tuple[str, str], deque[list[Any]]] = {}
        self.dead: dict[tuple[str, str], list[str]] = {}
        self.published: list[tuple[str, dict[str, Any]]] = []
        self._lock = threading.Lock()

    def register(self, topic: str, subscription: str) -> None:
        with self._lock:
            self.subs.setdefault(topic, set()).add(subscription)
            self.queues.setdefault((topic, subscription), deque())

    def publish(self, topic: str, envelope: dict[str, Any]) -> None:
        raw = json.dumps(envelope)
        with self._lock:
            self.published.append((topic, envelope))
            for sub in self.subs.get(topic, ()):
                self.queues[(topic, sub)].append([raw, 0])

    def publish_raw(self, topic: str, raw: str) -> None:
        with self._lock:
            for sub in self.subs.get(topic, ()):
                self.queues[(topic, sub)].append([raw, 0])

    def poll(self, topic: str, subscription: str, handler: Handler, max_messages: int = 10) -> int:
        self.register(topic, subscription)
        q = self.queues[(topic, subscription)]
        n = 0
        while q and n < max_messages:
            with self._lock:
                item = q.popleft()
            item[1] += 1
            n += 1
            try:
                handler(item[0], item[1])
            except PoisonMessageError as e:
                self.dead.setdefault((topic, subscription), []).append(item[0])
                self._dead_letter(topic, subscription, item[0], e.message)
            except Exception as e:
                if item[1] >= self.max_delivery_count:
                    self.dead.setdefault((topic, subscription), []).append(item[0])
                    self._dead_letter(topic, subscription, item[0], f"max delivery count: {type(e).__name__}")
                else:
                    with self._lock:
                        q.append(item)
        return n

    def replay_dead_letters(self, topic: str, subscription: str) -> int:
        msgs = self.dead.pop((topic, subscription), [])
        for raw in msgs:
            self.queues[(topic, subscription)].append([raw, 0])
        return len(msgs)


class RedisStreamBus(EventBus):
    """Local development broker. Topic = stream, subscription = consumer group."""

    def __init__(self, url: str, max_delivery_count: int = 5, consumer_name: str | None = None):
        super().__init__(max_delivery_count)
        import redis

        self.r = redis.Redis.from_url(url, decode_responses=True)
        self.consumer = consumer_name or f"c-{int(time.time() * 1000) % 100000}"
        self._groups: set[tuple[str, str]] = set()

    def ping(self) -> None:
        self.r.ping()

    def _ensure_group(self, topic: str, sub: str) -> None:
        if (topic, sub) in self._groups:
            return
        try:
            self.r.xgroup_create(topic, sub, id="0", mkstream=True)
        except Exception as e:
            if "BUSYGROUP" not in str(e):
                raise
        self._groups.add((topic, sub))

    def publish(self, topic: str, envelope: dict[str, Any]) -> None:
        self.r.xadd(topic, {"body": json.dumps(envelope), "event_type": envelope.get("event_type", "")}, maxlen=100000)

    def poll(self, topic: str, subscription: str, handler: Handler, max_messages: int = 10) -> int:
        self._ensure_group(topic, subscription)
        msgs: list[tuple[str, dict[str, str]]] = []
        claimed = self.r.xautoclaim(topic, subscription, self.consumer, min_idle_time=5000, count=max_messages)
        msgs.extend(claimed[1] if claimed else [])
        if not msgs:
            resp = self.r.xreadgroup(subscription, self.consumer, {topic: ">"}, count=max_messages, block=1000)
            for _stream, entries in resp or []:
                msgs.extend(entries)
        for msg_id, fields in msgs:
            if fields is None:
                continue
            raw = fields.get("body", "")
            pending = self.r.xpending_range(topic, subscription, min=msg_id, max=msg_id, count=1)
            count = pending[0]["times_delivered"] if pending else 1
            try:
                handler(raw, count)
                self.r.xack(topic, subscription, msg_id)
            except PoisonMessageError as e:
                self._to_dlq(topic, subscription, msg_id, raw, e.message)
            except Exception as e:
                if count >= self.max_delivery_count:
                    self._to_dlq(topic, subscription, msg_id, raw, f"max delivery count: {type(e).__name__}")
                # else: stays pending and is re-claimed after min_idle_time (retry with backoff)
        return len(msgs)

    def _to_dlq(self, topic: str, sub: str, msg_id: str, raw: str, reason: str) -> None:
        self.r.xadd(f"{topic}.{sub}.deadletter", {"body": raw, "reason": reason})
        self.r.xack(topic, sub, msg_id)
        self._dead_letter(topic, sub, raw, reason)

    def replay_dead_letters(self, topic: str, subscription: str) -> int:
        dlq = f"{topic}.{subscription}.deadletter"
        entries = self.r.xrange(dlq)
        for entry_id, fields in entries:
            self.r.xadd(topic, {"body": fields["body"], "replayed": "1"})
            self.r.xdel(dlq, entry_id)
        return len(entries)


class ServiceBusBus(EventBus):
    """Azure Service Bus. Uses managed identity (DefaultAzureCredential) unless a connection
    string is given (local emulator only). Dead-lettering after max delivery count is also
    enforced by the subscription's MaxDeliveryCount setting."""

    def __init__(self, namespace: str | None, connection_string: str | None, max_delivery_count: int = 5):
        super().__init__(max_delivery_count)
        from azure.servicebus import ServiceBusClient

        if connection_string:
            self.client = ServiceBusClient.from_connection_string(connection_string)
        else:
            from azure.identity import DefaultAzureCredential

            self.client = ServiceBusClient(fully_qualified_namespace=namespace, credential=DefaultAzureCredential())
        self._senders: dict[str, Any] = {}
        self._lock = threading.Lock()

    def publish(self, topic: str, envelope: dict[str, Any]) -> None:
        from azure.servicebus import ServiceBusMessage

        with self._lock:
            sender = self._senders.get(topic)
            if sender is None:
                sender = self.client.get_topic_sender(topic_name=topic)
                self._senders[topic] = sender
        msg = ServiceBusMessage(
            json.dumps(envelope), message_id=envelope["event_id"], correlation_id=envelope.get("correlation_id"),
            content_type="application/json", subject=envelope["event_type"],
            application_properties={"event_type": envelope["event_type"], "event_version": envelope.get("event_version", 1)},
        )
        sender.send_messages(msg)

    def poll(self, topic: str, subscription: str, handler: Handler, max_messages: int = 10) -> int:
        with self.client.get_subscription_receiver(topic_name=topic, subscription_name=subscription, max_wait_time=5) as rcv:
            msgs = rcv.receive_messages(max_message_count=max_messages, max_wait_time=5)
            for m in msgs:
                raw = str(m)
                count = (m.delivery_count or 0) + 1
                try:
                    handler(raw, count)
                    rcv.complete_message(m)
                except PoisonMessageError as e:
                    rcv.dead_letter_message(m, reason="EVENT_DEAD_LETTER", error_description=e.message[:200])
                    self._dead_letter(topic, subscription, raw, e.message)
                except Exception as e:
                    if count >= self.max_delivery_count:
                        rcv.dead_letter_message(m, reason="MaxDeliveryCount", error_description=type(e).__name__)
                        self._dead_letter(topic, subscription, raw, f"max delivery count: {type(e).__name__}")
                    else:
                        rcv.abandon_message(m)
            return len(msgs)

    def replay_dead_letters(self, topic: str, subscription: str) -> int:
        from azure.servicebus import ServiceBusMessage, ServiceBusSubQueue

        n = 0
        with self.client.get_subscription_receiver(topic_name=topic, subscription_name=subscription,
                                                   sub_queue=ServiceBusSubQueue.DEAD_LETTER, max_wait_time=5) as rcv, \
                self.client.get_topic_sender(topic_name=topic) as sender:
            for m in rcv.receive_messages(max_message_count=100, max_wait_time=5):
                sender.send_messages(ServiceBusMessage(str(m), application_properties={"replayed": True}))
                rcv.complete_message(m)
                n += 1
        return n


_bus: EventBus | None = None


def make_bus(settings: Settings | None = None) -> EventBus:
    s = settings or get_settings()
    if s.bus_backend == "servicebus":
        return ServiceBusBus(s.servicebus_namespace, s.servicebus_connection_string, s.max_delivery_count)
    if s.bus_backend == "redis":
        return RedisStreamBus(s.redis_url, s.max_delivery_count, consumer_name=s.service_name)
    return InMemoryBus(s.max_delivery_count)
