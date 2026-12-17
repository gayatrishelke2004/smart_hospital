# Architecture

## Logical view

```mermaid
flowchart LR
  subgraph Clients
    P[Patient portal / chat]
    S[Staff UI / API client]
  end
  P & S --> APIM[Azure API Management<br/>JWT, rate limit, size limit, correlation id]
  APIM --> GW[api-gateway backend<br/>external ingress, APIM IPs only]
  subgraph CAE[Azure Container Apps environment - internal ingress]
    GW --> ID[identity]
    GW --> PAT[patient] & DOC[doctor-staff] & APP[appointment] & EMR[emr] & LAB[lab]
    GW --> PHA[pharmacy] & BIL[billing] & BED[bed-ward] & NOT[notification]
    GW --> ORC[orchestrator<br/>LangGraph]
    ORC -- A2A --> AG1[concierge] & AG2[triage] & AG3[clinical docs] & AG4[lab results] & AG5[pharmacy safety] & AG6[billing/insurance] & AG7[operations]
    AG1 & AG2 & AG3 & AG4 & AG5 & AG6 & AG7 -- MCP --> MCP[mcp-servers<br/>7 curated servers]
    MCP -- REST with caller token --> APP & PAT & EMR & LAB & PHA & BIL & BED & NOT
    APP --> DOC
  end
  PAT & APP & EMR & LAB & PHA & BIL & BED & NOT <-. outbox / subscriptions .-> SB[(Azure Service Bus<br/>8 topics, DLQ)]
  ORC <-. events .-> SB
  PAT & DOC & APP & EMR & LAB & PHA & BIL & BED & NOT & ORC --> PG[(PostgreSQL Flexible Server<br/>one database per service)]
  AG1 & AG2 & AG3 & AG4 & AG5 & AG6 & AG7 --> AOAI[Azure OpenAI] & SRCH[Azure AI Search]
  AG6 -. optional .-> FDY[Foundry Agent Service]
  BIL --> BLOB[(Blob Storage<br/>invoices)]
  CAE --> KV[Key Vault] 
  CAE --> AI[Application Insights + Log Analytics<br/>traces, metrics, logs, workbooks, alerts]
```

## Communication patterns (section 3.4)

| Pattern | Implementation |
|---|---|
| Synchronous REST through the gateway | APIM -> `api-gateway` -> `/<service>/v1/...` |
| Service-to-service REST | `shcommon.resilience.ServiceClient` (timeouts, retries for idempotent calls, circuit breaker, correlation id + traceparent); e.g. appointment -> doctor-staff slot lookup with slot-cache fallback |
| Publish / subscribe | `publish_event()` writes to the outbox in the business transaction; `OutboxRelay` publishes; `EventConsumer` validates the envelope, skips duplicates, continues the trace, dead-letters poison messages |
| Saga (choreography) | Admission -> charges -> discharge -> invoice; compensation `AdmissionCancelled` voids open charges and releases the bed |
| MCP | `agents/mcp_servers/servers.py`: one FastMCP server per service, typed tools, caller token forwarded |
| A2A | `agents/core/a2a.py`: agent card at `/.well-known/agent-card.json`, JSON-RPC `message/send`; orchestrator client |

## A request end to end (scenario 1)

1. Patient -> APIM -> gateway -> orchestrator `POST /v1/chat` (token validated three times: APIM, gateway, orchestrator).
2. Orchestrator graph: `input_guard` (red flags, injection, privacy) -> `route` (role -> agent) -> `agent` (A2A to concierge).
3. Concierge parses the request (model or rules), calls MCP `search_slots` with the patient's token; MCP -> appointment-service -> doctor-staff.
4. Two slots proposed; conversation state saved in the LangGraph checkpoint. Patient replies "1".
5. Concierge calls `book_appointment(confirmed=true)`; appointment-service inserts the slot lock and appointment and writes `AppointmentBooked` to the outbox in one transaction.
6. Relay publishes; notification-service consumes (same trace via `traceparent`), schedules confirmation + 24 h + 2 h reminders.
7. `sh.appointments.booked{channel=agent}` increments; the whole flow is one trace and one `correlation_id`.

## Autonomy and approvals

| Agent | Level | Human step |
|---|---|---|
| Concierge | L3 | Patient must confirm the slot; tool refuses `confirmed=false` |
| Triage | L1 | Nurse confirms; red flags escalate immediately (rules, before the model) |
| Clinical documentation | L2 | Doctor edits/approves the draft (approval queue) |
| Lab results | L3 (critical page) / L2 (explanation) | Doctor releases the explanation |
| Pharmacy safety | L1 | Pharmacist approves, adjusts or overrides with a reason |
| Billing and insurance | L2 | Billing officer approves the claim submission |
| Operations | L1 | Advisory only |

Approvals pause the LangGraph thread (`interrupt_before=["approval"]`), appear in `GET /v1/approvals` for the right role, expire after `APPROVAL_TIMEOUT_MIN` (failed_work + metric), and resume with the approver's token.
