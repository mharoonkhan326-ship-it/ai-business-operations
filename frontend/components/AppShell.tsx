"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { api, clearBusiness, selectBusiness, selectedBusiness, type BusinessCard } from "../services/api";

const LINKS = [
  ["Overview", "/app"],
  ["Orders", "/app/orders"],
  ["Reports", "/app/reports"],
  ["Inbox", "/app/inbox"],
  ["Customers", "/app/customers"],
  ["Products", "/app/products"],
  ["Product discovery", "/app/discovery"],
  ["Integrations", "/app/integrations"],
  ["AI settings", "/app/ai"],
  ["Notifications", "/app/notifications"],
  ["Activity", "/app/activity"],
  ["Billing", "/app/billing"],
  ["Business", "/app/settings"],
];

function goLogin() {
  window.location.assign("/login");
}

export default function AppShell({ children }: { children: ReactNode }) {
  const path = usePathname();
  const [open, setOpen] = useState(false);
  const [businesses, setBusinesses] = useState<BusinessCard[]>([]);
  const [name, setName] = useState("");
  const [ready, setReady] = useState(false);

  useEffect(() => {
    api<{ user: { full_name: string }; businesses: BusinessCard[] }>("/api/auth/me")
      .then((data) => {
        setName(data.user.full_name);
        setBusinesses(data.businesses);
        const ids = new Set(data.businesses.map((business) => business.id));
        const current = selectedBusiness();
        if (!current || !ids.has(current)) {
          if (data.businesses[0]) selectBusiness(data.businesses[0].id);
          else clearBusiness();
        }
        setReady(true);
      })
      .catch(() => {
        if (window.location.pathname.startsWith("/app")) goLogin();
        else setReady(true);
      });
  }, []);

  async function logout() {
    clearBusiness();
    try {
      await api("/api/auth/logout", { method: "POST" });
    } catch {
      // Leave even if the session is already gone or the request fails.
    }
    goLogin();
  }

  return (
    <div className="shell">
      <aside className={open ? "sidebar open" : "sidebar"}>
        <p className="brand">AI Ops</p>
        {LINKS.map(([label, href]) => (
          <Link key={href} className={path === href ? "nav-link active" : "nav-link"} href={href} onClick={() => setOpen(false)}>
            {label}
          </Link>
        ))}
      </aside>
      <main className="main">
        <div className="topbar">
          <button className="button-secondary menu-button" type="button" onClick={() => setOpen((value) => !value)}>Menu</button>
          <strong>{name || "Dashboard"}</strong>
          <div>
            {businesses.length > 1 ? (
              <select
                value={selectedBusiness()}
                onChange={(event) => {
                  selectBusiness(event.target.value);
                  window.location.reload();
                }}
              >
                {businesses.map((business) => (
                  <option key={business.id} value={business.id}>{business.name}</option>
                ))}
              </select>
            ) : null}{" "}
            {ready ? (
              <button className="button-secondary" type="button" onClick={logout}>Sign out</button>
            ) : (
              <a className="button-secondary" href="/login">Sign in</a>
            )}
          </div>
        </div>
        {ready ? children : <p className="muted">Loading the dashboard…</p>}
      </main>
    </div>
  );
}
