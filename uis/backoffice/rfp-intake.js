"use strict";

const byId = (id) => document.getElementById(id);
const form = byId("rfp-upload");
const error = byId("rfp-error");
const notice = byId("rfp-notice");
const tickets = byId("rfp-tickets");
const retry = byId("retry-intake");
const proposal = byId("generate-proposal");
const locationPath = "/api/rfp-intake/tickets";
let selected = null;
let generation = 0;
let renderedVersion = null;
let client;
const liveTickets = new Map();
const liveStatus = byId("rfp-live-status");

async function accessToken() {
    if (!window.supabase) throw new Error("The sign-in service could not be loaded.");
    client ??= window.supabase.createClient(window.SUPABASE_URL, window.SUPABASE_PUBLISHABLE_KEY);
    const { data } = await client.auth.getSession();
    if (!data.session) throw new Error("Sign in to the ERP in this browser to access Marketing intake.");
    return data.session.access_token;
}

async function request(path, options = {}) {
    const response = await fetch(path, {
        ...options,
        headers: { Authorization: `Bearer ${await accessToken()}`, ...options.headers },
        cache: "no-store",
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : `Intake returned HTTP ${response.status}.`);
    return body;
}

function append(parent, tag, content) {
    const node = document.createElement(tag);
    node.textContent = content;
    parent.append(node);
    return node;
}

function list(parent, values) {
    const element = append(parent, "ul", "");
    for (const value of values) append(element, "li", value);
}

async function reviewAction(path, input) {
    await request(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(input),
    });
    await refresh();
}

function renderApproval(parent, ticket) {
    if (!ticket.approval) return;
    append(parent, "h3", "Department approvals");
    for (const conflict of ticket.approval.conflicts) {
        append(parent, "p", `${conflict.id} · ${conflict.arbiter} · ${conflict.action}`);
    }
    const rows = Object.values(ticket.approval.sections);
    if (ticket.approval.ceo) rows.push(ticket.approval.ceo);
    for (const row of rows) {
        const panel = append(parent, "details", "");
        append(panel, "summary", `${row.owner} · ${row.approval_status} · v${row.version}`);
        append(panel, "p", row.content).style.whiteSpace = "pre-wrap";
        if (row.approved_sections) {
            for (const item of row.approved_sections) {
                append(panel, "h4", item.department_id);
                append(panel, "p", item.content);
                append(panel, "pre", JSON.stringify(item.terms, null, 2));
            }
            if (row.intake_budget) append(panel, "p", row.intake_budget);
        }
        if (row.evaluation_results) {
            const evaluation = row.evaluation_results;
            append(panel, "p", `Legibility ${evaluation.readability.pass ? "passed" : "flagged"} · Relevance ${evaluation.relevance.pass ? "passed" : "flagged"} · Compliance ${evaluation.compliance.pass ? "passed" : "flagged"}`);
            append(panel, "p", evaluation.feedback_for_generator);
        }
        if (row.terms?.setup_business_days != null) {
            append(panel, "p", `Setup: ${row.terms.setup_business_days} business days`);
        }
        if (row.terms?.unit_price) {
            const price = row.terms.unit_price;
            append(panel, "p", `Per ${price.basis}: USD ${price.usd} / COP ${price.cop}`);
        }
        if (row.terms?.annual_usd) {
            append(panel, "p", `Annual estimate: USD ${row.terms.annual_usd} / COP ${row.terms.annual_cop}`);
        }
        if (row.key_aspects?.open_questions?.length) list(panel, row.key_aspects.open_questions);
        if (row.key_aspects?.evidence?.length) {
            const evidence = append(panel, "details", "");
            append(evidence, "summary", "Source excerpts");
            list(evidence, row.key_aspects.evidence.map((entry) => `Page ${entry.page}: ${entry.quote}`));
        }
        if (row.decision) append(panel, "p", `${row.decision.approver} · ${row.decision.at} · ${row.decision.comment}`);
        if (!ticket.assigned_departments.includes(row.department_id)) continue;
        const path = `${locationPath}/${ticket.ticket_id}/approvals/${row.department_id}`;
        if (row.approval_status === "pending") {
            const comment = append(append(panel, "label", "Decision notes "), "textarea", "");
            comment.maxLength = 1200;
            const actions = { approve: "Approve", reject: "Reject" };
            if (row.department_id !== "ceo") actions.request_changes = "Request changes";
            for (const [action, label] of Object.entries(actions)) {
                const button = append(panel, "button", label);
                button.addEventListener("click", async () => {
                    button.disabled = true;
                    try { await reviewAction(`${path}/resume`, { action, version: row.version, comment: comment.value }); }
                    catch (failure) { error.textContent = failure.message; }
                    finally { button.disabled = false; }
                });
            }
        } else if (row.department_id !== "ceo" && ["rejected", "request_changes"].includes(row.approval_status)) {
            if (row.version >= 4) {
                append(panel, "p", "Revision limit reached. Marketing must coordinate manual follow-up.");
                continue;
            }
            const content = append(append(panel, "label", "Revised section "), "textarea", "");
            content.value = row.content;
            const inputs = {};
            const fields = {
                setup_business_days: "Setup in business days", annual_usd: "Annual estimate in USD",
                annual_cop: "Annual estimate in COP", unit_usd: "Unit amount in USD",
                unit_cop: "Unit amount in COP",
            };
            for (const [key, label] of Object.entries(fields)) {
                inputs[key] = append(append(panel, "label", label), "input", "");
                inputs[key].type = "number";
                inputs[key].step = key === "setup_business_days" ? "1" : "0.01";
                inputs[key].value = (key.startsWith("unit_") ? row.terms.unit_price?.[key.slice(5)] : row.terms[key]) ?? "";
            }
            const basis = append(append(panel, "label", "Unit basis "), "select", "");
            for (const value of ["event", "cover"]) append(basis, "option", value).value = value;
            basis.value = row.terms.unit_price?.basis ?? "event";
            const save = append(panel, "button", "Evaluate revision");
            save.addEventListener("click", async () => {
                save.disabled = true;
                try {
                    const value = (key) => inputs[key].value || null;
                    const terms = {
                        setup_business_days: value("setup_business_days"),
                        annual_usd: value("annual_usd"), annual_cop: value("annual_cop"),
                        unit_price: value("unit_usd") || value("unit_cop") ? {
                            basis: basis.value, usd: value("unit_usd"), cop: value("unit_cop"),
                        } : null,
                    };
                    await reviewAction(`${path}/revision`, { version: row.version, content: content.value, terms });
                } catch (failure) { error.textContent = failure.message; }
                finally { save.disabled = false; }
            });
        }
    }
    if (ticket.approval.trace) {
        const trace = append(parent, "details", "");
        append(trace, "summary", "Approval trace");
        for (const entry of ticket.approval.trace) {
            append(trace, "p", `${entry.at} · ${entry.actor} · ${entry.node}`);
        }
    }
}

function render(ticket) {
    byId("ticket-detail").hidden = false;
    byId("ticket-title").textContent = ticket.filename;
    const label = `${ticket.status} · ${ticket.job_state}`;
    if (byId("ticket-status").textContent !== label) byId("ticket-status").textContent = label;
    byId("ticket-reason").textContent = ticket.reason || "";
    const interrupted = ["failed", "stalled"].includes(ticket.job_state);
    retry.hidden = byId("upload-panel").hidden || !(ticket.status === "discarded" || (ticket.status === "analyzing" && interrupted));
    const retryProposal = ["drafting", "under_evaluation"].includes(ticket.status) && interrupted;
    proposal.hidden = byId("upload-panel").hidden || (ticket.status !== "intake_complete" && !retryProposal);
    byId("begin-approval").hidden = !ticket.proposal_handoff || Boolean(ticket.approval);
    byId("final-document").hidden = !ticket.final_document;
    proposal.textContent = retryProposal ? "Retry proposal" : "Generate pricing proposal";
    const version = JSON.stringify([ticket.ticket_id, ticket.status, ticket.job_state, ticket.updated_at]);
    if (renderedVersion === version) return;
    renderedVersion = version;
    const results = byId("ticket-results");
    results.replaceChildren();
    renderApproval(results, ticket);
    if (!ticket.metadata || !ticket.handoff) return;
    if (ticket.proposal_handoff) {
        append(results, "h3", "Pricing proposal drafts");
        if (ticket.proposal_handoff.ceo_approval === "required") {
            append(results, "p", "Mariana Restrepo must approve the annual contract value before release.");
        }
        for (const section of ticket.proposal_handoff.sections) {
            const panel = append(results, "details", "");
            const review = section.status === "needs_human_review";
            panel.open = review;
            append(panel, "summary", `${section.department_id} · ${section.owner} · ${review ? "Provisional — human review required" : "Evaluation passed"}`);
            const draft = append(panel, "p", section.draft_content);
            draft.style.whiteSpace = "pre-wrap";
            append(panel, "p", `Evaluation attempts: ${section.iteration}`);
            if (review) append(panel, "p", section.evaluation_results.feedback_for_generator);
        }
    }
    append(results, "h3", "Request details");
    const names = { client_name: "Client", location: "Service location", service_type: "Service", scope: "Scope", deadline: "Deadline", budget_range: "Budget" };
    const meta = append(results, "dl", "");
    for (const [key, label] of Object.entries(names)) {
        append(meta, "dt", label);
        append(meta, "dd", ticket.metadata[key] || "Not stated");
    }
    const metrics = ticket.metadata.readability;
    append(results, "p", `${metrics.words} words · about ${metrics.estimated_tokens} tokens · approximate Flesch–Kincaid ${metrics.flesch_kincaid_approx ?? "—"}`);
    append(results, "h3", "Department handoff");
    for (const section of ticket.department_sections) {
        const panel = append(results, "details", "");
        append(panel, "summary", `${section.department_id} · ${section.owner}`);
        append(panel, "p", section.key_aspects.review_action);
        list(panel, section.key_aspects.open_questions);
        list(panel, section.key_aspects.evidence.map((entry) => `Page ${entry.page}: ${entry.quote}`));
    }
    if (ticket.handoff.unresolved_routing.length) {
        append(results, "h3", "Routing questions for Marketing");
        list(results, ticket.handoff.unresolved_routing.map((row) => `${row.mentioned_department} · Page ${row.page}: ${row.quote}`));
    }
    if (ticket.handoff.conflicts.length) {
        append(results, "h3", "Conflicting figures");
        for (const conflict of ticket.handoff.conflicts) {
            append(results, "p", `${conflict.owner}: ${conflict.open_question}`);
            list(results, conflict.claims.map((row) => `${row.department_id} · Page ${row.page}: ${row.quote}`));
        }
    }
}

async function refresh() {
    const version = ++generation;
    const ticketId = selected;
    const [data, detail] = await Promise.all([
        request(locationPath),
        ticketId ? request(`${locationPath}/${ticketId}`) : null,
    ]);
    if (version !== generation) return;
    byId("upload-panel").hidden = !data.can_upload;
    const items = new Map(data.tickets.map((ticket) => [ticket.ticket_id, ticket]));
    for (const [id, ticket] of liveTickets) {
        if (!items.has(id)) items.set(id, ticket);
    }
    const ordered = [...items.values()].sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
    tickets.replaceChildren(...ordered.map(ticketRow));
    if (detail) render(detail);
    return data.can_upload;
}

async function reload() {
    try { const canUpload = await refresh(); error.textContent = ""; return canUpload; }
    catch (failure) { error.textContent = failure.message; }
}

form.addEventListener("submit", async (event) => {
    event.preventDefault();
    byId("submit-rfp").disabled = true;
    try {
        const ticket = await request(locationPath, { method: "POST", body: new FormData(form) });
        selected = ticket.ticket_id;
        notice.textContent = `Ticket created: ${ticket.ticket_id}`;
        form.reset();
        await reload();
    } catch (failure) { error.textContent = failure.message; }
    finally { byId("submit-rfp").disabled = false; }
});
retry.addEventListener("click", async () => {
    const ticketId = selected;
    if (!ticketId) return;
    retry.disabled = true;
    try {
        await request(`${locationPath}/${ticketId}/reprocess`, { method: "POST" });
        await reload();
    } catch (failure) { error.textContent = failure.message; }
    finally { retry.disabled = false; }
});
proposal.addEventListener("click", async () => {
    const ticketId = selected;
    if (!ticketId) return;
    proposal.disabled = true;
    try {
        await request(`${locationPath}/${ticketId}/proposal`, { method: "POST" });
        await reload();
    } catch (failure) { error.textContent = failure.message; }
    finally { proposal.disabled = false; }
});
byId("begin-approval").addEventListener("click", async () => {
    try { await reviewAction(`${locationPath}/${selected}/approvals`, {}); }
    catch (failure) { error.textContent = failure.message; }
});
byId("final-document").addEventListener("click", async () => {
    try {
        const response = await fetch(`${locationPath}/${selected}/final-document`, {
            headers: { Authorization: `Bearer ${await accessToken()}` },
        });
        if (!response.ok) throw new Error("The document download failed.");
        const link = document.createElement("a");
        link.href = URL.createObjectURL(await response.blob());
        link.download = `brasaland-proposal-${selected}.md`;
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    } catch (failure) { error.textContent = failure.message; }
});
byId("refresh-tickets").addEventListener("click", () => void reload());
void reload().then((canUpload) => {
    if (canUpload) void connectTicketEvents();
});

// Keep the selected ticket's processing and approval progress current.
window.setInterval(async () => {
    if (document.hidden || !selected) return;
    const version = generation;
    const ticketId = selected;
    try {
        const detail = await request(`${locationPath}/${ticketId}`);
        if (version !== generation || ticketId !== selected) return;
        const row = [...tickets.children].find((item) => item.dataset.ticketId === ticketId);
        if (row && row.firstChild.textContent !== ticketLabel(detail)) row.firstChild.textContent = ticketLabel(detail);
        render(detail);
    } catch (failure) { if (version === generation) error.textContent = failure.message; }
}, 5000);

function ticketLabel(ticket) {
    return `${ticket.filename} · ${ticket.status} · ${ticket.job_state}`;
}

function ticketRow(ticket) {
    const row = document.createElement("li");
    row.dataset.ticketId = ticket.ticket_id;
    const button = append(row, "button", ticketLabel(ticket));
    button.type = "button";
    button.setAttribute("aria-pressed", String(ticket.ticket_id === selected));
    button.addEventListener("click", () => { selected = ticket.ticket_id; void reload(); });
    return row;
}

async function connectTicketEvents() {
    let cursor = null;
    let delay = 1000;
    while (true) {
        const controller = new AbortController();
        let watchdog;
        const armWatchdog = () => {
            clearTimeout(watchdog);
            watchdog = setTimeout(() => controller.abort(), 35000);
        };
        try {
            const headers = { Authorization: `Bearer ${await accessToken()}`, Accept: "text/event-stream" };
            if (cursor !== null) headers["Last-Event-ID"] = cursor;
            armWatchdog();
            const response = await fetch("/api/rfp-intake/events", { headers, signal: controller.signal, cache: "no-store" });
            if (response.status === 401 || response.status === 403) {
                liveStatus.textContent = "Live updates stopped. Sign in with an authorized account.";
                return;
            }
            if (!response.ok || !response.headers.get("content-type")?.startsWith("text/event-stream")) {
                throw new Error("The live feed is unavailable.");
            }
            const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
            let pending = "";
            while (true) {
                const { done, value } = await reader.read();
                if (done) break;
                armWatchdog();
                pending += value;
                let end;
                while ((end = pending.indexOf("\n\n")) !== -1) {
                    const frame = pending.slice(0, end);
                    pending = pending.slice(end + 2);
                    const lines = frame.split("\n");
                    const event = lines.find((line) => line.startsWith("event: "))?.slice(7);
                    const id = lines.find((line) => line.startsWith("id: "))?.slice(4);
                    if (event === "rfp_stream_ready") {
                        if (await reload() !== true) throw new Error("Ticket refresh failed.");
                        liveStatus.textContent = "Live updates connected.";
                    } else if (event === "rfp_ticket_created") {
                        const ticket = JSON.parse(lines.find((line) => line.startsWith("data: ")).slice(6));
                        if (!liveTickets.has(ticket.ticket_id)) {
                            liveTickets.set(ticket.ticket_id, ticket);
                            if (![...tickets.children].some((row) => row.dataset.ticketId === ticket.ticket_id)) {
                                tickets.prepend(ticketRow(ticket));
                            }
                            byId("rfp-arrival").textContent = `New RFP · ${ticket.ticket_id} · Analyzing (needs processing)`;
                        }
                    }
                    if (id !== undefined) cursor = id;
                    if (event === "rfp_ticket_created" || frame.startsWith(":")) delay = 1000;
                }
            }
        } catch {
            // A network failure or idle stream follows the same replay path as EOF.
        } finally {
            clearTimeout(watchdog);
            controller.abort();
        }
        liveStatus.textContent = "Live updates disconnected. Reconnecting…";
        await new Promise((resolve) => setTimeout(resolve, delay));
        delay = Math.min(delay * 2, 30000);
    }
}
