"use client";

import { useEffect, useState } from "react";
import { api, money, when } from "@/services/api";

type Plan = { code: string; name: string; description: string; limits: Record<string, number>; price_minor: number | null; currency: string | null; price_note: string | null };
type Usage = {
  status: string;
  plan: Plan;
  period_end: string;
  inbound_messages: number;
  members: number;
  connected_accounts: number;
  automation_allowed: boolean;
};
type History = { id: string; event_type: string; status: string; amount_minor: number | null; currency: string | null; summary: string; created_at: string };
type Billing = { usage: Usage; history: History[]; payment_provider: string; price_note: string };

export default function BillingPage() {
  const [data, setData] = useState<Billing | null>(null);
  const [plans, setPlans] = useState<Plan[]>([]);
  const [error, setError] = useState("");

  function load() {
    Promise.all([api<Billing>("/api/billing"), api<Plan[]>("/api/billing/plans")])
      .then(([billing, catalog]) => {
        setData(billing);
        setPlans(catalog);
      })
      .catch((err: Error) => setError(err.message));
  }

  useEffect(() => {
    load();
  }, []);

  async function changePlan(plan_code: string) {
    try {
      await api("/api/billing/change-plan", { method: "POST", body: JSON.stringify({ plan_code }) });
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not change the plan");
    }
  }

  if (error) return <p className="error">{error}</p>;
  if (!data) return <p className="muted">Loading billing…</p>;

  return (
    <section>
      <h1>Billing</h1>
      <p className="muted">{data.price_note} Payment provider: {data.payment_provider}.</p>
      <div className="stats">
        <article className="panel stat"><span className="muted">Plan</span><strong>{data.usage.plan.name}</strong></article>
        <article className="panel stat"><span className="muted">Status</span><strong>{data.usage.status}</strong></article>
        <article className="panel stat"><span className="muted">Messages this month</span><strong>{data.usage.inbound_messages}</strong></article>
        <article className="panel stat"><span className="muted">Automation</span><strong>{data.usage.automation_allowed ? "On" : "Off"}</strong></article>
      </div>
      <h2>Plans</h2>
      <div className="cards">
        {plans.map((plan) => (
          <article className="panel" key={plan.code}>
            <h3>{plan.name}</h3>
            <p>{plan.description}</p>
            <p className="tiny">{plan.price_note || (plan.price_minor != null ? money(plan.price_minor, plan.currency || "PKR") : "Price not set")}</p>
            <p className="tiny muted">Messages {plan.limits.inbound_messages_per_month} · accounts {plan.limits.connected_accounts} · members {plan.limits.members}</p>
            <button className="button" type="button" disabled={plan.code === data.usage.plan.code} onClick={() => changePlan(plan.code)}>
              {plan.code === data.usage.plan.code ? "Current plan" : "Switch without payment"}
            </button>
          </article>
        ))}
      </div>
      <h2>History</h2>
      <div className="table-wrap">
        <table>
          <thead><tr><th>When</th><th>Event</th><th>Status</th><th>Summary</th></tr></thead>
          <tbody>
            {data.history.map((item) => (
              <tr key={item.id}>
                <td>{when(item.created_at)}</td>
                <td>{item.event_type}</td>
                <td>{item.status}</td>
                <td>{item.summary}{item.amount_minor != null ? ` · ${money(item.amount_minor, item.currency || "PKR")}` : ""}</td>
              </tr>
            ))}
            {data.history.length === 0 ? <tr><td colSpan={4}>No billing events.</td></tr> : null}
          </tbody>
        </table>
      </div>
    </section>
  );
}
