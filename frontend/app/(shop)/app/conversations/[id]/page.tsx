"use client";

import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import BackBar from "@/components/BackBar";
import { api, when } from "@/services/api";

type Conversation = {
  id: string;
  channel: string;
  status: string;
  customer_name: string;
  assignment: string;
  customer_language: string;
  summary: string;
  related_orders: { id: string; order_status: string; payment_status: string }[];
  messages: {
    id: string;
    direction: string;
    content: string;
    platform: string;
    delivery_status: string;
    detected_language: string;
    owner_translation: string;
    media_kind: string;
    created_at: string;
  }[];
};

export default function ConversationPage() {
  const params = useParams<{ id: string }>();
  const [row, setRow] = useState<Conversation | null>(null);
  const [error, setError] = useState("");

  function load() {
    api<Conversation>(`/api/conversations/${params.id}`).then(setRow).catch((err: Error) => setError(err.message));
  }

  useEffect(() => {
    load();
  }, [params.id]);

  async function resume() {
    try {
      await api(`/api/conversations/${params.id}/resume`, { method: "POST" });
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not resume");
    }
  }

  if (error) return <p className="error">{error}</p>;
  if (!row) return <p className="muted">Loading conversation…</p>;

  return (
    <section>
      <BackBar href="/app/inbox" parent="Inbox" current="Conversation" />
      <h1>{row.customer_name}</h1>
      <p className="tiny muted">{row.channel} · assignment {row.assignment === "not_available" ? "not available on this channel" : row.assignment}</p>
      <p className="tiny muted">Detected customer language: {row.customer_language || "not set"}. Original messages stay unchanged.</p>
      <p>{row.summary}</p>
      <div>Status: <span className="pill">{row.status}</span> <button className="button-secondary" type="button" onClick={resume}>Resume</button></div>
      {row.related_orders.length > 0 ? (
        <p className="tiny">Related orders: {row.related_orders.map((order) => `${order.order_status} / ${order.payment_status}`).join(", ")}</p>
      ) : <p className="tiny muted">No related orders on this platform.</p>}
      <div className="grid">
        {row.messages.map((message) => (
          <article className="panel" key={message.id}>
            <p className="tiny muted">{message.direction} · {message.platform} · {message.media_kind} · {message.detected_language || "language unknown"} · {message.delivery_status} · {when(message.created_at)}</p>
            <p>{message.content}</p>
            {message.owner_translation ? <p className="tiny">For your dashboard: {message.owner_translation}</p> : null}
          </article>
        ))}
      </div>
    </section>
  );
}
