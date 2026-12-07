"use client";

import { useEffect, useState } from "react";
import { api, shortId, when } from "@/services/api";

type Entry = {
  id: string;
  action: string;
  entity_type: string;
  entity_id: string | null;
  created_at: string;
};

export default function ActivityPage() {
  const [rows, setRows] = useState<Entry[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    api<Entry[]>("/api/audit").then(setRows).catch((err: Error) => setError(err.message));
  }, []);

  return (
    <section>
      <h1>Activity</h1>
      <p className="muted">Recent actions recorded for this business. This list does not include another business.</p>
      {error ? <p className="error">{error}</p> : null}
      <div className="table-wrap">
        <table>
          <thead>
            <tr><th>When</th><th>Action</th><th>Record</th></tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id}>
                <td>{when(row.created_at)}</td>
                <td>{row.action}</td>
                <td>{row.entity_type} {row.entity_id ? shortId(row.entity_id) : ""}</td>
              </tr>
            ))}
            {rows.length === 0 ? <tr><td colSpan={3}>No activity yet.</td></tr> : null}
          </tbody>
        </table>
      </div>
    </section>
  );
}
