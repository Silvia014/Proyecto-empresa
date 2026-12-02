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

async function request(path, options = {}) {
    if (!window.supabase) throw new Error("The sign-in service could not be loaded.");
    client ??= window.supabase.createClient(window.SUPABASE_URL, window.SUPABASE_PUBLISHABLE_KEY);
    const { data } = await client.auth.getSession();
    if (!data.session) throw new Error("Sign in to the ERP in this browser to access Marketing intake.");
    const response = await fetch(path, {
        ...options,
        headers: { Authorization: `Bearer ${data.session.access_token}` },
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

function render(ticket) {
    byId("ticket-detail").hidden = false;
    byId("ticket-title").textContent = ticket.filename;
    const label = `${ticket.status} · ${ticket.job_state}`;
    if (byId("ticket-status").textContent !== label) byId("ticket-status").textContent = label;
    byId("ticket-reason").textContent = ticket.reason || "";
    const interrupted = ["failed", "stalled"].includes(ticket.job_state);
    retry.hidden = !(ticket.status === "discarded" || (ticket.status === "analyzing" && interrupted));
    const retryProposal = ["drafting", "under_evaluation"].includes(ticket.status) && interrupted;
    proposal.hidden = ticket.status !== "intake_complete" && !retryProposal;
    proposal.textContent = retryProposal ? "Retry proposal" : "Generate pricing proposal";
    const version = JSON.stringify([ticket.ticket_id, ticket.status, ticket.job_state, ticket.updated_at]);
    if (renderedVersion === version) return;
    renderedVersion = version;
    const results = byId("ticket-results");
    results.replaceChildren();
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
    tickets.replaceChildren();
    for (const item of data.tickets) {
        const row = append(tickets, "li", "");
        const button = append(row, "button", `${item.filename} · ${item.status} · ${item.job_state}`);
        button.type = "button";
        button.setAttribute("aria-pressed", String(item.ticket_id === selected));
        button.addEventListener("click", () => { selected = item.ticket_id; void reload(); });
    }
    if (detail) render(detail);
}

async function reload() {
    try { await refresh(); error.textContent = ""; }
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
byId("refresh-tickets").addEventListener("click", () => void reload());
void reload();
window.setInterval(() => { if (!document.hidden) void reload(); }, 5000);
