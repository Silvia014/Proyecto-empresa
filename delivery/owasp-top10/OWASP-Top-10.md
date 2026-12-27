# Brasaland web security review

**Sign-off pending.** This review covers the repository at 2a3825b and the changes on this branch. See the [baseline](baseline.md) and [host rollout](host.md). The [OWASP 2021 edition](https://owasp.org/Top10/2021/) matches the course numbering. Each cell states applicability and the evidence available. Applicability means the risk needs a control. It does not imply a confirmed defect or a passing deployment.

## Findings and disposition

| Priority | Before | Change and evidence | Still required |
|---|---|---|---|
| High, A05 | Three unrestricted host bindings | Production Compose now binds 3000, 3001 and 8000 to 127.0.0.1. Rendered configuration passed. | Validate same-host HTTPS proxy, provider rules and host firewall before switching. |
| High, A05 | Both production services started as root by default | Compose selects API UID 10001. UI image selects node. Both prohibit gaining privileges. Isolated permission checks passed. | Full image checks and staging startup with real storage configuration. |
| Medium, A09 | chat.js logged raw responses and parser errors | Success logging removed. HTTP and parse diagnostics retain status only. JavaScript syntax passed. | Confirm redaction in deployed browser and telemetry. |
| Moderate, A06 | UI dependency installation reported one moderate advisory | Recorded during npm ci. No package change made. | Identify affected dependency and runtime relevance, remediate and retest. |

No critical finding was established by these checks. Missing evidence prevents a critical-free attestation.

## Assessment by application

Backend paths below are relative to services/api/app unless otherwise specified. Test names refer to tests/pipelines.

| Category | Backend | Frontend | Agent and tools |
|---|---|---|---|
| A01 Broken Access Control | Applies. rfp_routes.py requires staff for events. test_rfp_events covers authentication and replay. Verify audience filtering in staging. | Applies. ERP app/api/staff/suppliers/route.ts restricts management to admin roles. Confirm supplier status approval separately. | Applies. test_brasaland_mcp_server rejects inventory writes and wrong scopes. test_agent_guardrails checks branch filtering. |
| A02 Cryptographic Failures | Applies. ordering/routes.py validates customer bearer tokens via configured Supabase URL. Verify HTTPS and POS secret custody in deployment. | Applies. account.js sends bearer tokens. Confirm HTTPS enforcement at the edge. | Applies. hostinger-api/api/chat.js reads OPENAI_API_KEY server-side and calls HTTPS. Key rotation and checkpoint encryption remain unverified. |
| A03 Injection | Applies. ordering/routes.py binds customer_id in the loyalty account query. Other queries need independent coverage. | Applies. chat.js renders messages using textContent. | Applies. rag/guardrails.py separates untrusted content. The new synthetic loyalty request stopped before graph invocation. |
| A04 Insecure Design | Applies. ordering/routes.py records pending payment. POS settlement and loyalty adjustment approvals remain unverified. | Applies. Staff supplier roles alone do not demonstrate explicit confirmation. | Applies. test_agent_memory covers proposal approval and rejection. Financial actions need separate evidence below. |
| A05 Security Misconfiguration | Applies. API loopback mapping and non-root override verified in Compose. Host policy pending. | Applies. Both UI ports restricted. Nginx configuration passed as node in an isolated image. | Applies. MCP bearer requirement tested. No standalone MCP publication in production Compose. Check deployed transport. |
| A06 Vulnerable and Outdated Components | Applies. services/Dockerfile uses frozen uv.lock. Production advisory coverage pending. | Applies. uis/Dockerfile.prod uses npm ci. One moderate advisory remains open. | Applies. Graph and MCP dependencies share uv.lock. The test suite checks behavior only. |
| A07 Identification and Authentication Failures | Applies. rfp_routes.py bounds SSE lifetime by session expiry. | Applies. ERP lib/staff-auth.ts calls Supabase getUser. Validate logout across open sessions. | Applies. test_brasaland_mcp_server covers bearer enforcement. test_manager_chat exercises reconnect. Verify revoked sessions separately. |
| A08 Software and Data Integrity Failures | Applies. Frozen Python dependency resolution. Base image provenance remains unverified. | Applies. UI package-lock.json and npm ci constrain installs. Release artifact integrity pending. | Applies. test_agent_guardrails checks document and tool isolation. Verify knowledge-base publisher controls. |
| A09 Security Logging and Monitoring Failures | Applies. rfp_routes.py uses audit records. Retention and alert delivery pending. | Applies. Removed chat response bodies from console diagnostics. | Applies. Guardrail tests require a block event without the submitted prompt. Verify aggregation and alerts. |
| A10 Server-Side Request Forgery | Applies. ordering/routes.py constructs the authentication URL from deployment configuration. Verify allowed destinations and redirects. | Does not apply to browser-only chat rendering. Server-side ERP requests remain in scope under backend controls. | Applies. Hostinger chat uses a fixed OpenAI endpoint. MCP destination and outbound network policy need deployment evidence. |

## Ownership and acceptance

Proposed owners for the briefing inventory are Operations Engineering for manager support and ticket SSE/WebSocket, Knowledge Engineering for training RAG, Backend for incident and inventory MCP, Procurement for supplier suggestions, Commerce for POS and Brasa Points, and Web for public ordering and ERP. The graph and knowledge-base tests cover shared RAG behavior. Independent deployment of the training assistant, supplier suggestion pipeline and POS connector remains unconfirmed. The supplier ordering procedure in docs/company-knowledge-base documents human work.

Before enabling automated actions, obtain a denied unapproved transaction and an approved, attributable staging record for each of mass campaigns, above-threshold supplier orders, points changes and supplier status changes. Procurement must supply its threshold. Memory approval tests cannot establish these guarantees. Keep evidence private and redact customer, payroll and payment data under Colombia Law 1581 of 2012 and Florida FIPA.

## Reproduction

Run from the root with the locked development dependencies and Docker Compose v2.

```bash
python3 scripts/check_production_config.py
node --check chat.js
RAG_CHECKPOINT_DB="$(mktemp -d)/test.sqlite" .venv/bin/python -m pytest -q tests/pipelines/test_{agent_guardrails,agent_memory,rag_graph,brasaland_mcp_server,rfp_events,manager_chat}.py
```

Local results were 56 passed, successful syntax validation and passing Compose checks. The added other@example.invalid case uses a synthetic manager request. It asserts the graph is never called and the raw question stays out of logs. This covers one manager path only.

Full builds exceeded local disk capacity. Reduced Docker builds exercised the actual account and permission steps without application dependencies. API UID 10001 could read but could not write services/api/app/main.py and could create files in all three mode 0700 directories. Nginx passed nginx -t as UID 1000 with a local API hostname mapping. The production-hardening workflow repeats checks against full builds. Require those results, staging smoke tests and private host evidence before approval.
