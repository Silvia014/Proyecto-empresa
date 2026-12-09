# Brasaland manager support agent memory

This extends the authenticated LangGraph agent used by restaurant managers. The same graph still reads company documents through RAG and live incident or inventory information through MCP. A memory-enabled generation call also returns a typed, optional proposal. The API validates that proposal, records it as pending and presents it beside the answer.

## What can be remembered

- Recurring location corrections for opening and closing hours, supplier delivery days and an approved set of procedure exception codes.
- Reusable causes of repeated zero-sales escalations, when the MCP response verifies two distinct resolved incidents at the same branch with the matching cause. The remembered cause helps with context. The agent checks MCP for the actual status of later incidents.
- The authenticated manager's recurring report format, using summary, bullets or table.

The memory database stores bounded values and canonical identifiers. It excludes customer personal data, individual staff pay, one-off requests and complaints, and raw user or tool messages. The audit references the originating turn by ID and records only the normalized proposition and decision. A live query such as yesterday's average ticket, a thank-you, and a one-time translation request are three examples that should produce no proposal.

## Storage, access and cleanup

SQLite supports atomic decision updates, unique pending proposals and in-place consolidation without another service. The separate database defaults to `.local/agent-memory.sqlite3`. Docker Compose mounts a persistent `agent_memory` volume. Other deployments need a writable persistent volume and a single instance using that database. For a multi-instance deployment use a shared transactional store before enabling this feature.

The caller's identity comes from the existing staff authorization dependency. Set `AGENT_MEMORY_ACCESS_JSON` on the API to map authenticated staff UUIDs to canonical incident branch IDs and supplier-directory IDs authorized at each branch. An empty supplier list grants location memory access without supplier proposals. With no mapping, the agent can still remember its manager's report format. A caller may use a canonical branch name (underscores or spaces) in the request or pass an authorized `location_id` to the FastAPI endpoint. If several assigned branches are mentioned, specify the branch before proposing a correction. Provision mappings with actual IDs from the existing location and supplier records.

Each conversation and manager has at most one pending proposal. Resolution classifies the first line as approval, rejection, edit or discard. A follow-up can be sent on the next line. Ambiguous messages are treated as a new question while the proposal is discarded. Edits preserve the original scope and topic and must pass the same value restrictions. A different escalation cause requires fresh MCP verification and a new proposal. The ERP submits the proposal ID so a stale reply cannot confirm a replacement. Changing the subject does not authorize a write.

Accepted facts replace the current value for the same scope, category and topic. Each scope retains at most 100 memories and generation reads at most 12. Memories expire after 90 days, unanswered proposals close after 24 hours, and audit records are retained for 365 days. Cleanup runs on memory-enabled requests. The audit records proposal, originating run ID, decision, authenticated approver or rejector and timestamps. Automated expiration has no human decider. The audit transaction and approved memory update commit together.

## Decisiones de diseño

1. **Tipo de memoria.** Brasaland necesita memoria episódica consolidada. Una interacción puede producir un hecho operativo reutilizable, que se guarda como un registro estructurado por gerente o por local, categoría y tema. Una consulta exacta permite recuperar la versión vigente, aplicar permisos y reemplazar o borrar un recuerdo concreto. La búsqueda vectorial aporta valor al RAG para encontrar documentos, pero no hace falta para localizar el horario de un día en un restaurante conocido. Un grafo de conocimiento sería útil con preguntas que exigieran recorrer dependencias entre varios locales, proveedores e incidentes. Este hito recupera registros por ámbito y no necesita esas relaciones.

2. **Datos excluidos.** La memoria excluye datos personales de clientes de Brasa Points, cifras individuales de nómina o compensación y hechos de un solo uso, como una queja puntual o el resultado de una consulta sobre ventas de ayer. Las fuentes para esos datos siguen siendo el CRM, los sistemas de RR. HH. y el pipeline correspondiente. La memoria guarda valores de un esquema cerrado y la auditoría referencia el turno de origen por ID, sin copiar el mensaje ni el contenido del incidente. La confirmación de un gerente no puede convertir una categoría prohibida en un recuerdo válido.

3. **Qué se olvida.** Una corrección aprobada sustituye el valor anterior del mismo tema. Se conservan hasta 100 recuerdos por ámbito y se recuperan hasta 12 por turno. Los recuerdos caducan a los 90 días para reducir el uso de horarios, entregas y excepciones que pudieron cambiar. Una propuesta sin respuesta se descarta a las 24 horas, sin modificar la memoria y sin atribuir la decisión a una persona. Esa decisión sigue en auditoría, con una retención de 365 días. La limpieza se ejecuta en solicitudes con memoria habilitada, así que el descarte físico ocurre durante la primera ejecución posterior al vencimiento.

4. **Defensa frente a correcciones falsas.** El servidor toma la identidad del gerente de la sesión y restringe los locales y proveedores mediante la configuración de acceso. Valida el candidato antes de registrarlo, exige un fragmento del mensaje que respalde la propuesta y guarda solo valores y códigos permitidos. Para recordar una causa de escalación exige dos incidentes distintos, resueltos, del mismo local y compatibles con esa causa en MCP. La confirmación explícita se vincula a la propuesta concreta y queda en auditoría. Estos controles reducen el riesgo, pero la aprobación de un gerente autorizado no demuestra que un nuevo horario o día de entrega sea cierto. La implementación permite rastrear y sustituir ese recuerdo y exige consultar MCP para confirmar el estado de un incidente nuevo. Verificar automáticamente horarios y entregas requeriría una fuente operativa independiente.

5. **Un solo agente.** El mismo nodo del grafo devuelve la respuesta y un campo opcional de propuesta en una salida estructurada. Después, código determinista valida el candidato, clasifica la respuesta de confirmación y registra la decisión en SQLite. La autoevaluación no requiere una segunda llamada de generación ni coordinar otro agente. Se conserva el enrutamiento que ya tenía LangGraph entre RAG y MCP.

## Evidence

The runnable integration evidence uses the actual API handler, compiled LangGraph and temporary SQLite. The classifier, document retrieval and generation gateway are replaced by deterministic fixtures to avoid external services.

```bash
uv run pytest tests/pipelines/test_agent_memory.py tests/pipelines/test_rag_graph.py tests/pipelines/test_brasaland_mcp_server.py -q
```

| Cycle | Conversation | Verified outcome |
| --- | --- | --- |
| Approved | “From now on, use a table for my reports.” → proposal → “Yes” → new conversation, “Prepare the weekly report.” | Before approval, no memory exists. After approval, the new conversation uses table format. Another manager receives the default. Audit links the originating run to the approver and timestamp. |
| Rejected | “From now on, use a summary for my reports.” → proposal → “No” followed by “Prepare the weekly report.” | Audit records rejection. The follow-up still runs in that turn and returns the default format. No memory exists. |

The suite also covers Spanish edits, ambiguity, expiry, one pending proposal, manager isolation, prohibited inputs and location permission checks against simulated MCP records. Staging validation with real provider credentials, manager assignments and live MCP is a separate deployment check.
