"use client";

import { type FormEvent, useEffect, useRef, useState } from "react";
import { createClient } from "@/lib/supabase/client";

type Proposal = { id: string; prompt: string; language: string };
type Message = {
  message_id: string;
  role: "user" | "assistant";
  text: string;
  status: string;
  memory_proposal?: Proposal;
  memory_decision?: string;
};

export default function ManagerStreamChat({ endpoint }: { endpoint: string }) {
  const [sessionRevision, setSessionRevision] = useState(0);
  const [messages, setMessages] = useState<Message[]>([]);
  const [question, setQuestion] = useState("");
  const [ready, setReady] = useState(false);
  const [active, setActive] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const socket = useRef<WebSocket | null>(null);
  const sessionId = useRef("");

  useEffect(() => {
    let disposed = false;
    let attempts = 0;
    let timer: ReturnType<typeof setTimeout>;
    let sequence = 0;

    async function connect() {
      const { data: { session } } = await createClient().auth.getSession();
      if (disposed) return;
      if (!session) { setError("Sign in again to use Manager Support."); return; }
      const storageKey = `brasaland-manager-chat:${session.user.id}`;
      sessionId.current = (sessionRevision === 0 && sessionStorage.getItem(storageKey)) || sessionId.current || crypto.randomUUID();
      sessionStorage.setItem(storageKey, sessionId.current);
      const url = new URL(endpoint);
      url.pathname = `${url.pathname.replace(/\/$/, "")}/${sessionId.current}`;
      const connection = new WebSocket(url);
      socket.current = connection;
      connection.onopen = () => connection.send(JSON.stringify({ event: "authenticate", token: session.access_token }));
      connection.onmessage = (input) => {
        if (disposed) return;
        const {event, data} = JSON.parse(input.data);
        if (!data || data.session_id !== sessionId.current) return;
        if (event === "session_snapshot") {
          sequence = data.sequence;
          setMessages(data.messages);
          setActive(data.messages.some((item: Message) => item.status === "streaming"));
          setReady(true); setSending(false); setError(""); attempts = 0;
        } else if (event === "user_message" || event === "generation_started") {
          setMessages((current) => [...current, data]);
          if (event === "generation_started") { setActive(true); setSending(false); }
        } else if (event === "token_chunk" && data.sequence > sequence) {
          sequence = data.sequence;
          setMessages((current) => current.map((item) => item.message_id === data.message_id ? { ...item, text: item.text + data.token } : item));
        } else if (["generation_interrupted", "generation_completed", "generation_failed"].includes(event)) {
          setMessages((current) => current.map((item) => item.message_id === data.message_id ? data : item));
          setActive(false); setSending(false);
          if (event === "generation_failed") setError("The assistant could not complete its response. Try again.");
        } else if (event === "chat_error") {
          setError(data.message); setSending(false);
        }
      };
      connection.onclose = ({ code }) => {
        if (disposed) return;
        setReady(false); setSending(false);
        if (code === 1008) { setError("Chat access was denied. Sign in again or contact your administrator."); return; }
        setError("Connection lost. Reconnecting to your conversation…");
        timer = setTimeout(() => void start(), Math.min(15000, 500 * 2 ** attempts++));
      };
    }

    async function start() {
      try { await connect(); }
      catch { if (!disposed) setError("Could not open Manager Support. Check the chat connection settings."); }
    }
    void start();
    return () => { disposed = true; clearTimeout(timer); socket.current?.close(); };
  }, [endpoint, sessionRevision]);

  function send(text: string, proposalId?: string, stop = false) {
    if (!ready || sending || socket.current?.readyState !== WebSocket.OPEN) return;
    const value = text.trim();
    if (!value && !stop) return;
    const interrupt = active || stop;
    socket.current.send(JSON.stringify({
      event: interrupt ? "interrupt_requested" : "user_message",
      data: { session_id: sessionId.current, ...(interrupt ? { new_input: value } : { text: value }), memory_proposal_id: proposalId },
    }));
    setSending(true); setQuestion(""); setError("");
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    send(question);
  }

  const latest = messages.findLast((message) => message.role === "assistant");
  const proposal = latest?.memory_proposal;

  return <section className="max-w-3xl space-y-4 text-slate-900 dark:text-slate-100">
    <div className="flex items-center justify-between gap-3">
      <h2 className="text-xl font-semibold">Manager Support</h2>
      <button type="button" className="rounded-xl border px-3 py-1.5 text-sm" disabled={active || sending} onClick={() => {
        sessionId.current = crypto.randomUUID();
        setMessages([]); setReady(false); setError("");
        setSessionRevision((value) => value + 1);
      }}>New chat</button>
    </div>
    {!ready && !error && <p role="status">Connecting to chat…</p>}
    {error && <p role="alert">{error}</p>}
    <ol className="space-y-3">
      {messages.map((message) => <li key={message.message_id} className="rounded-xl border p-3">
        <p className="text-sm font-semibold">{message.role === "user" ? "You" : "Manager Support"}</p>
        <p className="whitespace-pre-wrap">{message.text || (message.status === "streaming" ? "Responding…" : "")}</p>
        {message.status === "interrupted" && <p className="text-sm">Interrupted</p>}
        {message.memory_decision && <p className="text-sm">Memory decision: {message.memory_decision}</p>}
      </li>)}
    </ol>
    {proposal && !active && <div className="space-x-3">
      <p>{proposal.prompt}</p>
      <button type="button" disabled={!ready || sending} onClick={() => send(proposal.language === "es" ? "Sí" : "Yes", proposal.id)}>Approve memory</button>
      <button type="button" disabled={!ready || sending} onClick={() => send("No", proposal.id)}>Decline memory</button>
    </div>}
    <form onSubmit={submit} className="space-y-2">
      <label htmlFor="manager-chat-question" className="block font-medium">Ask about restaurant operations</label>
      <textarea id="manager-chat-question" maxLength={2000} value={question} onChange={(event) => setQuestion(event.target.value)} className="w-full rounded-xl border bg-transparent p-3" />
      <div className="flex flex-wrap gap-3">
        <button type="submit" className="rounded-xl bg-[#5a1f2b] px-4 py-2 text-white disabled:opacity-50" disabled={!ready || sending || !question.trim()}>{active ? "Interrupt and send" : "Send"}</button>
        {active && <button type="button" className="rounded-xl border px-4 py-2" disabled={!ready || sending} onClick={() => send("", undefined, true)}>Stop response</button>}
      </div>
    </form>
  </section>;
}
