"use client";

import { FormEvent, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import BackBar from "@/components/BackBar";
import { api, money, when } from "@/services/api";

type Order = {
  id: string;
  customer_name: string;
  items: { product_name: string; variant_name: string | null; quantity: number; line_total_minor: number }[];
  delivery_minor: number;
  total_minor: number;
  currency: string;
  payment_status: string;
  order_status: string;
  delivery_address: string;
  customer_phone: string;
  created_at: string;
};

const PAYMENTS = ["unpaid", "pending", "paid", "failed", "refunded"];

export default function OrderPage() {
  const params = useParams<{ id: string }>();
  const [order, setOrder] = useState<Order | null>(null);
  const [error, setError] = useState("");

  function load() {
    api<Order>(`/api/orders/${params.id}`).then(setOrder).catch((err: Error) => setError(err.message));
  }

  useEffect(() => {
    load();
  }, [params.id]);

  async function setPayment(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    try {
      const updated = await api<Order>(`/api/orders/${params.id}/payment`, {
        method: "PATCH",
        body: JSON.stringify({
          payment_status: form.get("payment_status"),
          evidence_note: form.get("evidence_note") || "",
        }),
      });
      setOrder(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update payment");
    }
  }

  if (error) return <p className="error">{error}</p>;
  if (!order) return <p className="muted">Loading order…</p>;

  return (
    <section className="split">
      <div className="panel">
        <BackBar href="/app/orders" parent="Orders" current="Order" />
        <h1>{order.customer_name}</h1>
        <p className="muted">{order.order_status} · {when(order.created_at)}</p>
        <p>{order.delivery_address}<br />{order.customer_phone}</p>
        <ul>
          {order.items.map((item, index) => (
            <li key={index}>{item.quantity} × {item.product_name}{item.variant_name ? ` (${item.variant_name})` : ""} — {money(item.line_total_minor, order.currency)}</li>
          ))}
        </ul>
        <p>Delivery {money(order.delivery_minor, order.currency)}</p>
        <p><strong>Total {money(order.total_minor, order.currency)}</strong></p>
      </div>
      <form className="form panel" onSubmit={setPayment}>
        <h2>Payment</h2>
        <p>Current status: <span className="pill">{order.payment_status}</span></p>
        <label>Status
          <select name="payment_status" defaultValue={order.payment_status}>
            {PAYMENTS.map((status) => <option key={status} value={status}>{status}</option>)}
          </select>
        </label>
        <label>Evidence note<textarea name="evidence_note" placeholder="How payment was confirmed" /></label>
        <button className="button" type="submit">Update payment</button>
      </form>
    </section>
  );
}
