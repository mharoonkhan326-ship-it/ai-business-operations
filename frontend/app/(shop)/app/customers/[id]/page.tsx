"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import BackBar from "@/components/BackBar";
import { api, money, shortId, when } from "@/services/api";

type Detail = {
  id: string;
  display_name: string;
  phone: string | null;
  orders: { id: string; order_status: string; payment_status: string; total_minor: number; currency: string; created_at: string }[];
  conversations: { id: string; channel: string; status: string; updated_at: string }[];
};

export default function CustomerPage() {
  const params = useParams<{ id: string }>();
  const [row, setRow] = useState<Detail | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api<Detail>(`/api/customers/${params.id}`).then(setRow).catch((err: Error) => setError(err.message));
  }, [params.id]);

  if (error) return <p className="error">{error}</p>;
  if (!row) return <p className="muted">Loading customer…</p>;

  return (
    <section>
      <BackBar href="/app/customers" parent="Customers" current={row.display_name} />
      <h1>{row.display_name}</h1>
      <p className="muted">{row.phone || "No phone"}</p>
      <div className="cards">
        <div className="panel">
          <h2>Orders</h2>
          {row.orders.length === 0 ? <p>None yet.</p> : row.orders.map((order) => (
            <p key={order.id}>
              <Link href={`/app/orders/${order.id}`}>{shortId(order.id)}</Link> · {order.order_status} · {order.payment_status} · {money(order.total_minor, order.currency)}
              <span className="tiny muted"> {when(order.created_at)}</span>
            </p>
          ))}
        </div>
        <div className="panel">
          <h2>Conversations</h2>
          {row.conversations.length === 0 ? <p>None yet.</p> : row.conversations.map((item) => (
            <p key={item.id}>
              <Link href={`/app/conversations/${item.id}`}>{item.channel}</Link> · {item.status}
              <span className="tiny muted"> {when(item.updated_at)}</span>
            </p>
          ))}
        </div>
      </div>
    </section>
  );
}
