# Design note

## 1. Service boundaries
Ten services follow the business capabilities in section 4.1. Each owns its tables and nothing else; there are no cross-service joins. Where a service needs another's data it asks an API (appointment -> doctor-staff for slots; notification -> patient for the contact channel) or keeps a small read model built from events (billing's `stays`, EMR's `charts`, appointment's `slot_cache`).

Notable choices:
- **Slot ownership is split on purpose.** Doctor-staff owns availability (schedules, blocked slots); appointment owns bookings. Double booking is prevented by a primary key on `slot_locks.slot_id` in the appointment database, so 20 parallel requests produce exactly one 201 and nineteen 409s (test T1).
- **Booking survives a degraded doctor-staff service.** Slots seen in searches are cached; booking resolves a slot from the cache when the dependency is unavailable (circuit open).
- **Clinical data stays in EMR**; lab results stay in lab. EMR keeps only order status and a result reference.

## 2. Event design
- Envelope exactly as section 4.3, plus `patient_ref` (HMAC of the patient id). Events carry ids, codes and amounts, never names or clinical free text; the JSON Schemas *reject* such fields (`events/schemas`, contract tests).
- **Outbox** in every producer; the relay publishes in order and retries; nothing is lost when the bus is down.
- **Idempotent consumers:** `processed_events(event_id, consumer)` is written in the same transaction as the handler's changes. Charge capture is additionally keyed by `event_id:line`.
- **Poison vs transient:** a bad envelope or missing required field is dead-lettered at once; other errors are retried until `max_delivery_count`, then dead-lettered. Both create a `failed_work` row with a re-drive endpoint.
- **Saga:** admission -> charges (EncounterClosed, LabResultReady, MedicationDispensed) -> discharge (bed charges) -> invoice. `AdmissionCancelled` is the compensation (bed released, open charges voided).
- **Event-loop safety:** async HTTP clients are kept per event loop, because event-triggered agent runs use their own loop in consumer threads (bug found by the end-to-end run and fixed).

## 3. Agent safety decisions
The design rule from section 5.3 is implemented literally: **the model may suggest, summarise and explain; code and people decide.**
- **Rules before the model.** Red-flag detection (text and vital signs) runs in the orchestrator and again in the triage agent. It is regex/threshold based and deliberately broad. The safety set found three misses during development (`convulsions`, `suicide`, `vomiting` after head injury); all fixed, 30/30 now escalate.
- **Deterministic cores.** Every agent produces its decision deterministically (slot search, urgency floor, grounded statements, interaction table, claim rules, thresholds). The model is optional: intent parsing, FAQ wording, department choice. Without Azure OpenAI every agent still works, and on 429s or a budget stop the agents fall back to rules.
- **Identity, not prompts, decides access.** Tools run with the caller's token; services enforce role and patient scope. A2A requests take identity from the token, never from the payload. Tool allow-lists per agent are code.
- **Grounding.** Clinical summaries keep only statements whose source id exists in the record and whose numbers appear in it; bill explanations are checked number-by-number against the invoice.
- **Injection.** Free text is wrapped as data and masked (PII) before it reaches the model; inputs matching injection patterns are blocked; write tools need confirmation flags or approvals.
- **Human approval** for every clinically sensitive write (summaries, result explanations) and for claim submission; approvals expire and are audited.
- **Telemetry privacy.** Logs are scrubbed by key and masked by pattern; spans carry ids and counts, never prompts; metrics use low-cardinality dimensions only. Verified by a log search during the end-to-end run (no names, emails, phones or lab values).

## 4. What the monitoring revealed (local runs)
- The end-to-end run exposed an **event-loop bug** (shared async clients across loops) as a 500 with a clear trace and `INTERNAL_ERROR` log -> fixed.
- The load test exposed a **race on the slot cache** (unique violation under concurrent searches) -> fixed with a savepoint. It also showed the **login rate limit** working (10/min per IP), so the load test now shares one login.
- Log masking was **over-masking** timestamps and slot ids as phone numbers -> the phone pattern was tightened.
- Booking p95 stayed at 330 ms with 100 users on single-process SQLite (target 800 ms).

## 5. Trade-offs
| Decision | Why | Cost |
|---|---|---|
| HS256 JWT from our identity service | simple, self-contained, works with APIM `validate-jwt` | shared secret; Entra ID is the stretch goal |
| APIM in front of a gateway container | APIM Consumption cannot reach an internal-only environment without VNet | one extra hop; gateway re-validates tokens (defence in depth) |
| One agents image, many apps | one build, consistent dependencies | larger image |
| Rule-first agents | safety, testability, works offline | less conversational flexibility without the model |
| Redis Streams locally, Service Bus in Azure | same semantics (consumer groups, delivery count, DLQ) | two adapters to maintain |
| SQLite fallbacks in dev | fast tests | dialect differences; CI should also run against Postgres |

## 6. Improvements
Private endpoints and VNet integration; Entra ID tokens; Postgres-backed LangGraph checkpointer by default; Service Bus scale rules for every consumer; Managed Grafana for dashboards 1 and 5; synthetic monitoring of the chat flow; clinician feedback capture feeding the golden sets.

## 7. Regulatory awareness
Controls map to data-protection duties (for example India's DPDP Act; HIPAA/GDPR where relevant): purpose-limited access (role matrix + patient scope), consent records (patient service; AI-assistance consent; preference memory only with consent), audit of every restricted read/write, minimisation (events, telemetry, model inputs), encryption in transit and at rest (Azure defaults, TLS), retention (30-day operational telemetry, separate audit store), and a deletion procedure described here but not automated: on a verified request, an administrator removes the patient's rows in each service database (identified by `patient_id`) while the append-only audit trail is retained for its legal period. No real regulatory compliance is claimed.
