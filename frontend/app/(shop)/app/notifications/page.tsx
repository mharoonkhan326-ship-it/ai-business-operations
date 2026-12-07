"use client";

import { useEffect, useState } from "react";
import { api, when } from "@/services/api";

type Notice = { id: string; type: string; title: string; body: string; read_at: string | null; created_at: string };

export default function NotificationsPage() {
  const [rows, setRows] = useState<Notice[]>([]);
  const [error, setError] = useState("");

  function load() {
    api<Notice[]>("/api/notifications").then(setRows).catch((err: Error) => setError(err.message));
  }

  useEffect(() => {
    load();
  }, []);

  async function markRead(id: string) {
    try {
      await api(`/api/notifications/${id}/read`, { method: "POST" });
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update the notice");
    }
  }

  return (
    <section>
      <h1>Notifications</h1>
      {error ? <p className="error">{error}</p> : null}
      <div className="grid">
        {rows.map((row) => (
          <article className="panel" key={row.id}>
            <p className="tiny muted">{row.type} · {when(row.created_at)}</p>
            <h2>{row.title}</h2>
            <p>{row.body}</p>
            {row.read_at ? <span className="pill">Read</span> : <button className="button-secondary" type="button" onClick={() => markRead(row.id)}>Mark read</button>}
          </article>
        ))}
        {rows.length === 0 ? <p>No notifications.</p> : null}
      </div>
    </section>
  );
}
