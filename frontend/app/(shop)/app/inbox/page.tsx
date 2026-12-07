"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, shortId, when } from "@/services/api";

type Platform = {
  id: string;
  name: string;
  available: boolean;
  customer_inbox?: boolean;
  sales?: boolean;
  note: string;
};

function inboxChannels(items: Platform[]) {
  return items.filter((item) => item.available);
}

type Row = {
  id: string;
  channel: string;
  status: string;
  unread_count: number;
  customer_name: string;
  ai_status: string;
  assignment: string;
  last_message: string;
  updated_at: string;
  related_orders: number;
};

export default function InboxPage() {
  const [channel, setChannel] = useState("");
  const [rows, setRows] = useState<Row[]>([]);
  const [platforms, setPlatforms] = useState<Platform[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!channel || platforms.length === 0) return;
    const allowed = inboxChannels(platforms).some((item) => item.id === channel);
    if (!allowed) {
      setError("");
      setChannel("");
    }
  }, [channel, platforms]);

  useEffect(() => {
    let current = true;
    setError("");
    const query = channel ? `?channel=${encodeURIComponent(channel)}` : "";
    api<{ conversations: Row[]; platforms: Platform[] }>(`/api/inbox${query}`)
      .then((data) => {
        if (!current) return;
        const listed = inboxChannels(data.platforms);
        if (channel && !listed.some((item) => item.id === channel)) {
          setError("");
          setPlatforms(data.platforms);
          setChannel("");
          return;
        }
        setError("");
        setRows(data.conversations);
        setPlatforms(data.platforms);
      })
      .catch((err: Error) => {
        if (!current) return;
        if (channel && err.message === "That channel is not part of this inbox.") {
          setError("");
          setChannel("");
          return;
        }
        setError(err.message);
      });
    return () => {
      current = false;
    };
  }, [channel]);

  const filters = inboxChannels(platforms);
  const selected = filters.find((item) => item.id === channel);

  return (
    <section>
      <h1>Inbox</h1>
      <p className="muted">WhatsApp, Instagram, Messenger, and Telegram show chats after you connect them. Daraz, AliExpress, Shopify, TikTok Shop, and Temu show the records stored for that shop.</p>
      {error ? <p className="error">{error}</p> : null}
      <div className="row filter-row">
        <button className={channel === "" ? "button" : "button-secondary"} type="button" onClick={() => { setError(""); setChannel(""); }}>All</button>
        {filters.map((item) => (
          <button
            key={item.id}
            className={item.id === channel ? "button" : "button-secondary"}
            type="button"
            onClick={() => { setError(""); setChannel(item.id); }}
          >
            {item.id === "messenger" ? "Messenger" : item.name}
          </button>
        ))}
      </div>
      {selected && !selected.customer_inbox ? <p className="muted">{selected.note}</p> : null}
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Customer</th>
              <th>Platform</th>
              <th>Status</th>
              <th>Unread</th>
              <th>AI</th>
              <th>Latest</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id}>
                <td><Link href={`/app/conversations/${row.id}`}>{row.customer_name}</Link></td>
                <td>{row.channel}</td>
                <td>{row.status}</td>
                <td>{row.unread_count}</td>
                <td>{row.ai_status}{row.assignment === "not_available" ? "" : ` · ${row.assignment}`}</td>
                <td>{row.last_message || "No messages"} · {when(row.updated_at)} · {shortId(row.id)} · orders {row.related_orders}</td>
              </tr>
            ))}
            {rows.length === 0 ? <tr><td colSpan={6}>No conversations for this filter.</td></tr> : null}
          </tbody>
        </table>
      </div>
    </section>
  );
}
