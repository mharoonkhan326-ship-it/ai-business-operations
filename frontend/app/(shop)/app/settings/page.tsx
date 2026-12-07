"use client";

import { FormEvent, useEffect, useState } from "react";
import { api } from "@/services/api";

type Business = {
  name: string;
  description: string;
  category: string;
  contact_email: string | null;
  contact_phone: string | null;
  address: string | null;
  operating_hours: string | null;
  currency: string;
  delivery_rules: { area: string; charge_minor: number }[];
  payment_methods: string[];
};

type Member = { user_id: string; email: string; full_name: string; role: string };

export default function SettingsPage() {
  const [business, setBusiness] = useState<Business | null>(null);
  const [members, setMembers] = useState<Member[]>([]);
  const [error, setError] = useState("");
  const [currencyQuery, setCurrencyQuery] = useState("");
  const [currencies, setCurrencies] = useState<{ code: string; label: string }[]>([]);
  const [rules, setRules] = useState<{ area: string; charge_minor: number }[]>([]);
  const [areaDraft, setAreaDraft] = useState("");
  const [chargeDraft, setChargeDraft] = useState("0");
  const [emailVerified, setEmailVerified] = useState(true);
  const [notice, setNotice] = useState("");

  function load() {
    Promise.all([api<Business>("/api/business"), api<Member[]>("/api/members")])
      .then(([profile, people]) => {
        setBusiness(profile);
        setMembers(people);
        setRules(profile.delivery_rules || []);
      })
      .catch((err: Error) => setError(err.message));
  }

  useEffect(() => {
    load();
    api<{ user: { email_verified: boolean } }>("/api/auth/me")
      .then((data) => setEmailVerified(data.user.email_verified))
      .catch(() => setEmailVerified(true));
    const names = new Intl.DisplayNames(["en"], { type: "currency" });
    const choices = Intl.supportedValuesOf("currency").map((code) => ({
      code,
      label: `${names.of(code) || code} (${code})`,
    }));
    choices.sort((left, right) => left.label.localeCompare(right.label));
    setCurrencies(choices);
  }, []);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!business) return;
    const form = new FormData(event.currentTarget);
    try {
      const updated = await api<Business>("/api/business", {
        method: "PATCH",
        body: JSON.stringify({
          name: form.get("name"),
          description: form.get("description") || "",
          category: form.get("category"),
          contact_email: form.get("contact_email") || "",
          contact_phone: form.get("contact_phone") || "",
          address: form.get("address") || "",
          operating_hours: form.get("operating_hours") || "",
          currency: form.get("currency") || "PKR",
          delivery_rules: rules,
          payment_methods: form.getAll("payment_methods"),
        }),
      });
      setBusiness(updated);
      setRules(updated.delivery_rules || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the business");
    }
  }

  async function addMember(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    try {
      await api("/api/members", {
        method: "POST",
        body: JSON.stringify({ email: form.get("email"), role: form.get("role") }),
      });
      formElement.reset();
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not add the member");
    }
  }

  function addArea() {
    const area = areaDraft.trim();
    const chargeMinor = Math.round(Number(chargeDraft) * 100);
    if (!area || Number.isNaN(chargeMinor) || chargeMinor < 0) {
      setError("Enter an area name and a delivery charge.");
      return;
    }
    setError("");
    setRules((current) => {
      const rest = current.filter((rule) => rule.area.toLowerCase() !== area.toLowerCase());
      return [...rest, { area, charge_minor: chargeMinor }];
    });
    setAreaDraft("");
    setChargeDraft("0");
  }

  async function resendVerification() {
    setError("");
    try {
      const result = await api<{ detail: string; verify_url?: string }>("/api/auth/resend-verification", { method: "POST" });
      setNotice(result.verify_url ? `${result.detail} ${result.verify_url}` : result.detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not send the verification email");
    }
  }

  if (!business) return <p className="muted">{error || "Loading business…"}</p>;

  return (
    <section className="split">
      <form className="form panel" onSubmit={save}>
        <h1>Business</h1>
        {error ? <p className="error">{error}</p> : null}
        {notice ? <p>{notice}</p> : null}
        {emailVerified ? null : (
          <p className="tiny">
            This account email is not verified.{" "}
            <button className="button-secondary" type="button" onClick={resendVerification}>Send verification email</button>
          </p>
        )}
        <label>Name<input name="name" defaultValue={business.name} required /></label>
        <label>Category<input name="category" defaultValue={business.category} /></label>
        <label>Description<textarea name="description" defaultValue={business.description} /></label>
        <label>Email<input name="contact_email" defaultValue={business.contact_email || ""} /></label>
        <label>Phone<input name="contact_phone" defaultValue={business.contact_phone || ""} /></label>
        <label>Address<textarea name="address" defaultValue={business.address || ""} /></label>
        <label>Hours<input name="operating_hours" defaultValue={business.operating_hours || ""} /></label>
        <label>Currency
          <input
            value={currencyQuery}
            onChange={(event) => setCurrencyQuery(event.target.value)}
            placeholder="Search by name or code"
            aria-label="Search currencies"
          />
          <select name="currency" defaultValue={business.currency} key={business.currency}>
            {(currencies.length ? currencies : [{ code: business.currency, label: business.currency }])
              .filter((item) => {
                const needle = currencyQuery.trim().toLowerCase();
                return !needle || item.code === business.currency || item.label.toLowerCase().includes(needle);
              })
              .map((item) => (
                <option key={item.code} value={item.code}>{item.label}</option>
              ))}
          </select>
        </label>
        <p className="tiny muted">Every currency code this browser supports. Amounts are still stored as hundredths of one unit.</p>
        <fieldset>
          <legend>Delivery areas</legend>
          {rules.length === 0 ? <p className="tiny muted">No areas yet. Orders need an area from this list.</p> : null}
          {rules.map((rule) => (
            <div className="row" key={rule.area}>
              <span>{rule.area} · {(rule.charge_minor / 100).toFixed(2)}</span>
              <button
                className="button-secondary"
                type="button"
                onClick={() => setRules((current) => current.filter((item) => item.area !== rule.area))}
              >
                Remove
              </button>
            </div>
          ))}
          <label>Area<input value={areaDraft} onChange={(event) => setAreaDraft(event.target.value)} placeholder="Karachi" /></label>
          <label>Charge<input value={chargeDraft} onChange={(event) => setChargeDraft(event.target.value)} type="number" min="0" step="0.01" /></label>
          <button className="button-secondary" type="button" onClick={addArea}>Add area</button>
          <p className="tiny muted">Add every area you deliver to, then save the business. Each area keeps its own charge.</p>
        </fieldset>
        <fieldset>
          <legend>Payment methods</legend>
          {["cash", "bank_transfer", "card_on_delivery", "easypaisa", "jazzcash"].map((method) => (
            <label key={method}>
              <span>
                <input name="payment_methods" type="checkbox" value={method} defaultChecked={business.payment_methods?.includes(method)} /> {method.replace(/_/g, " ")}
              </span>
            </label>
          ))}
        </fieldset>
        <button className="button" type="submit">Save business</button>
      </form>
      <div>
        <h2>Team</h2>
        <div className="table-wrap">
          <table>
            <thead><tr><th>Name</th><th>Email</th><th>Role</th></tr></thead>
            <tbody>
              {members.map((member) => (
                <tr key={member.user_id}><td>{member.full_name}</td><td>{member.email}</td><td>{member.role}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
        <form className="form panel" onSubmit={addMember}>
          <h3>Add a member</h3>
          <p className="tiny muted">The person must already have an account.</p>
          <label>Email<input name="email" type="email" required /></label>
          <label>Role
            <select name="role" defaultValue="staff">
              <option value="staff">Staff</option>
              <option value="admin">Admin</option>
            </select>
          </label>
          <button className="button" type="submit">Add</button>
        </form>
      </div>
    </section>
  );
}
