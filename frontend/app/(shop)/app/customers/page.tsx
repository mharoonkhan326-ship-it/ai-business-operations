"use client";

import { FormEvent, useEffect, useState } from "react";
import Link from "next/link";
import { api, when } from "@/services/api";

type Customer = { id: string; display_name: string; phone: string | null; created_at: string };

export default function CustomersPage() {
  const [rows, setRows] = useState<Customer[]>([]);
  const [error, setError] = useState("");

  function load() {
    api<Customer[]>("/api/customers").then(setRows).catch((err: Error) => setError(err.message));
  }

  useEffect(() => {
    load();
  }, []);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    try {
      await api("/api/customers", {
        method: "POST",
        body: JSON.stringify({
          display_name: form.get("display_name"),
          phone: form.get("phone") || null,
        }),
      });
      formElement.reset();
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the customer");
    }
  }

  return (
    <section className="split">
      <div>
        <h1>Customers</h1>
        {error ? <p className="error">{error}</p> : null}
        <div className="table-wrap">
          <table>
            <thead><tr><th>Name</th><th>Phone</th><th>Added</th></tr></thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id}>
                  <td><Link href={`/app/customers/${row.id}`}>{row.display_name}</Link></td>
                  <td>{row.phone || "—"}</td>
                  <td>{when(row.created_at)}</td>
                </tr>
              ))}
              {rows.length === 0 ? <tr><td colSpan={3}>No customers yet.</td></tr> : null}
            </tbody>
          </table>
        </div>
      </div>
      <form className="form panel" onSubmit={onSubmit}>
        <h2>Add a customer</h2>
        <label>Name<input name="display_name" required /></label>
        <label>Phone<input name="phone" /></label>
        <button className="button" type="submit">Save customer</button>
      </form>
    </section>
  );
}
