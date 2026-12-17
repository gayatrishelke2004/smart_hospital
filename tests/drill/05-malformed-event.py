#!/usr/bin/env python3
"""Drill 5: publish malformed events to a topic.
Expected: consumers dead-letter them at once (poison), sh.events.dead_lettered, alert fires,
other messages unaffected. Recovery: fix validation / replay valid messages (failed-work re-drive).
    python tests/drill/05-malformed-event.py --mode redis --redis redis://localhost:6379/0
    python tests/drill/05-malformed-event.py --mode servicebus --namespace <sb>.servicebus.windows.net
"""
import argparse
import json

BAD = ['{"this is": "not an envelope"}', "not json at all", json.dumps({"event_id": "x", "event_type": "LabResultReady"})]

ap = argparse.ArgumentParser()
ap.add_argument("--mode", choices=["redis", "servicebus"], default="redis")
ap.add_argument("--redis", default="redis://localhost:6379/0")
ap.add_argument("--namespace")
ap.add_argument("--topic", default="lab-events")
a = ap.parse_args()
if a.mode == "redis":
    import redis
    r = redis.Redis.from_url(a.redis)
    for b in BAD:
        r.xadd(a.topic, {"body": b, "event_type": "drill"})
else:
    from azure.identity import DefaultAzureCredential
    from azure.servicebus import ServiceBusClient, ServiceBusMessage
    with ServiceBusClient(a.namespace, DefaultAzureCredential()) as sb, sb.get_topic_sender(a.topic) as s:
        s.send_messages([ServiceBusMessage(b) for b in BAD])
print(f"published {len(BAD)} malformed messages to {a.topic}; check GET /v1/admin/failed-work on consumers and SH 4")
