"use client";

import Link from "next/link";
import { FormEvent, useEffect, useState } from "react";
import { api, money, selectBusiness } from "@/services/api";

type Stats = {
  total_orders: number;
  new_orders: number;
  pending_orders: number;
  completed_orders: number;
  verified_revenue_minor: number;
  currency: string;
  customer_enquiries: number;
  connected_platforms: number;
  ai_replies_24h: number;
  unread_notifications: number;
  period_label?: string;
};

export default function OverviewPage() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [needsBusiness, setNeedsBusiness] = useState(false);
  const [error, setError] = useState("");
  const [notices, setNotices] = useState<{ view: string; text: string }[]>([]);

  function load() {
    api<Stats>("/api/dashboard")
      .then((data) => {
        setStats(data);
        setNeedsBusiness(false);
        api<{ notices: { view: string; text: string }[] }>("/api/discovery/summary")
          .then((summary) => setNotices(summary.notices || []))
          .catch(() => setNotices([]));
      })
      .catch((err: Error) => {
        if (err.message.includes("Create a business")) setNeedsBusiness(true);
        else setError(err.message);
      });
  }

  useEffect(() => {
    load();
  }, []);

  async function createBusiness(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    try {
      const business = await api<{ id: string }>("/api/businesses", {
        method: "POST",
        body: JSON.stringify({
          name: form.get("name"),
          category: form.get("category"),
          plan_code: form.get("plan_code"),
        }),
      });
      selectBusiness(business.id);
      window.location.reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the business");
    }
  }

  if (needsBusiness) {
    return (
      <form className="form panel" onSubmit={createBusiness}>
        <h1>Create a business</h1>
        <p className="muted">The dashboard shows data only after a business exists.</p>
        <label>Business name<input name="name" required minLength={2} /></label>
        <label>
          Category
          <select name="category" defaultValue="retail">
            <option value="retail">Retail</option>
            <option value="clothing">Clothing</option>
            <option value="food">Food</option>
            <option value="services">Services</option>
          </select>
        </label>
        <label>
          Plan
          <select name="plan_code" defaultValue="starter">
            <option value="starter">Starter</option>
            <option value="growth">Growth</option>
            <option value="pro">Pro</option>
          </select>
        </label>
        {error ? <p className="error">{error}</p> : null}
        <button className="button" type="submit">Create business</button>
      </form>
    );
  }

  return (
    <section>
      <h1>Overview</h1>
      {stats?.period_label ? <p className="muted">Figures for {stats.period_label}. Past months stay available under Reports.</p> : null}
      {error ? <p className="error">{error}</p> : null}
      {stats ? (
        <div className="stats">
          <article className="panel stat"><span className="muted">Orders this month</span><strong>{stats.total_orders}</strong></article>
          <article className="panel stat"><span className="muted">New in 24h</span><strong>{stats.new_orders}</strong></article>
          <article className="panel stat"><span className="muted">Pending this month</span><strong>{stats.pending_orders}</strong></article>
          <article className="panel stat"><span className="muted">Delivered this month</span><strong>{stats.completed_orders}</strong></article>
          <article className="panel stat"><span className="muted">Paid revenue this month</span><strong>{money(stats.verified_revenue_minor, stats.currency)}</strong></article>
          <article className="panel stat"><span className="muted">Enquiries</span><strong>{stats.customer_enquiries}</strong></article>
          <article className="panel stat"><span className="muted">Connected channels</span><strong>{stats.connected_platforms}</strong></article>
          <article className="panel stat"><span className="muted">AI replies in 24h</span><strong>{stats.ai_replies_24h}</strong></article>
          <article className="panel stat"><span className="muted">Unread notices</span><strong>{stats.unread_notifications}</strong></article>
        </div>
      ) : null}
      {notices.length ? (
        <div className="panel">
          <h2>AI needs your attention</h2>
          {notices.map((notice) => (
            <p key={notice.text}>
              <Link href={`/app/discovery?view=${notice.view}`}>{notice.text}</Link>
            </p>
          ))}
        </div>
      ) : null}
      {stats || error ? null : (
        <p className="muted">Loading the dashboard…</p>
      )}
    </section>
  );
}
