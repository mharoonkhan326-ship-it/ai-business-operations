"use client";

import Link from "next/link";
import { FormEvent, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { api, money } from "@/services/api";

type Provider = { id: string; name: string; group: string; connected: boolean; note: string };
type Source = { id: string; platform: string; status: string; display_name: string; note: string };
type Draft = {
  id: string;
  name: string;
  sku: string;
  category: string;
  price_minor: number | null;
  discount_percent: number | null;
  catalog_status: string;
  confidence: string;
  source_platform: string;
  source_post_url: string;
  missing_count: number;
  sizes: string[];
  fields: { field_name: string; value_text: string; origin: string; state: string }[];
  offer: { id: string; status: string; note: string; sale_price_minor: number | null; discount_percent: number | null } | null;
  duplicate: { id: string; product_name: string; product_sku: string; score: number; reason: string; status: string } | null;
};
type Job = { id: string; source_platform: string; status: string; total_count: number; processed_count: number; failed_count: number; error: string };

const VIEWS = [
  ["discovered", "Discovered"],
  ["pending", "Pending verification"],
  ["already", "Already in store"],
  ["duplicates", "Duplicate candidates"],
  ["unavailable", "Unavailable"],
  ["offers", "Active offers"],
  ["jobs", "Import history"],
];

export default function DiscoveryPage() {
  const params = useSearchParams();
  const initial = params.get("view") || "discovered";
  const [view, setView] = useState(initial);
  const [query, setQuery] = useState("");
  const [providers, setProviders] = useState<Provider[]>([]);
  const [sources, setSources] = useState<Source[]>([]);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [offers, setOffers] = useState<Draft["offer"][]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<string[]>([]);

  function load(next = view, q = query) {
    setError("");
    api<Provider[]>("/api/discovery/providers")
      .then((data) => setProviders((data as unknown as { providers: Provider[] }).providers || []))
      .catch((err: Error) => setError(err.message));
    api<Source[]>("/api/discovery/sources").then(setSources).catch(() => setSources([]));
    if (next === "jobs") {
      api<Job[]>("/api/discovery/jobs").then(setJobs).catch((err: Error) => setError(err.message));
      return;
    }
    if (next === "offers") {
      api<Draft["offer"][]>("/api/discovery/offers?status=active").then(setOffers).catch((err: Error) => setError(err.message));
      return;
    }
    api<Draft[]>(`/api/discovery/drafts?view=${encodeURIComponent(next)}&q=${encodeURIComponent(q)}`)
      .then(setDrafts)
      .catch((err: Error) => setError(err.message));
  }

  useEffect(() => {
    load(initial);
    // The first view comes from the overview notification link.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initial]);

  async function connect(platform: string) {
    try {
      await api("/api/discovery/sources", { method: "POST", body: JSON.stringify({ platform }) });
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the source");
    }
  }

  async function sync(sourceId: string) {
    try {
      await api(`/api/discovery/sources/${sourceId}/sync`, { method: "POST" });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sync is not available");
    }
  }

  async function importCaption(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    try {
      await api("/api/discovery/imports", {
        method: "POST",
        body: JSON.stringify({
          platform: "caption",
          posts: [{ text: String(form.get("text") || ""), url: String(form.get("url") || ""), posted_at: String(form.get("posted_at") || "") || null }],
        }),
      });
      formElement.reset();
      setView("discovered");
      load("discovered", query);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Import failed");
    }
  }

  async function importCsv(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    try {
      await api("/api/discovery/imports/csv", {
        method: "POST",
        body: JSON.stringify({ csv_text: String(form.get("csv_text") || "") }),
      });
      formElement.reset();
      setView("discovered");
      load("discovered", query);
    } catch (err) {
      setError(err instanceof Error ? err.message : "CSV import failed");
    }
  }

  async function act(draftId: string, action: string, stockBySize?: Record<string, number>) {
    try {
      await api(`/api/discovery/drafts/${draftId}/decision`, {
        method: "POST",
        body: JSON.stringify({ action, stock_by_size: stockBySize || null }),
      });
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update the draft");
    }
  }

  async function saveField(draftId: string, fieldName: string, value: string, decision: string) {
    try {
      await api(`/api/discovery/drafts/${draftId}/fields`, {
        method: "POST",
        body: JSON.stringify({ field_name: fieldName, value, decision }),
      });
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save that field");
    }
  }

  async function resolve(candidateId: string, action: string) {
    try {
      await api(`/api/discovery/duplicates/${candidateId}`, {
        method: "POST",
        body: JSON.stringify({ action }),
      });
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not resolve the match");
    }
  }

  async function bulk() {
    try {
      const result = await api<{ approved: string[]; skipped: { reason: string }[] }>("/api/discovery/bulk-approve", {
        method: "POST",
        body: JSON.stringify({ draft_ids: selected }),
      });
      setSelected([]);
      if (result.skipped.length) setError(`${result.approved.length} approved. ${result.skipped.length} skipped because information is still missing.`);
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Bulk approval failed");
    }
  }

  return (
    <section>
      <h1>Product discovery</h1>
      <p className="muted">
        Drafts are created from captions and files you supply. Instagram, Facebook, Shopify, and marketplace accounts are not fetched until an official connection exists.
      </p>
      {error ? <p className="error">{error}</p> : null}
      <div className="panel">
        <h2>Product discovery sources</h2>
        {providers.map((provider) => (
          <article key={provider.id}>
            <strong>{provider.name}</strong>
            <p className="muted">{provider.connected ? "Connected" : "Not connected"}. {provider.note}</p>
            <button className="button" type="button" onClick={() => connect(provider.id)}>Save source</button>
          </article>
        ))}
        {sources.map((source) => (
          <div key={source.id}>
            {source.display_name}: {source.status.replaceAll("_", " ")}{" "}
            <button className="button" type="button" onClick={() => sync(source.id)}>Check sync</button>
          </div>
        ))}
      </div>
      <div className="split">
        <form className="form panel" onSubmit={importCaption}>
          <h2>Import a caption</h2>
          <label>Caption<textarea name="text" required /></label>
          <label>Original post URL<input name="url" /></label>
          <label>Post date<input name="posted_at" type="datetime-local" /></label>
          <button className="button" type="submit">Create draft</button>
        </form>
        <form className="form panel" onSubmit={importCsv}>
          <h2>Import CSV</h2>
          <p className="muted">Columns: name, price, stock, sku, category. Uncertain rows stay drafts.</p>
          <label>CSV<textarea name="csv_text" required placeholder={"name,price,stock,sku\nBlue Notebook,500,4,NOTE-1"} /></label>
          <button className="button" type="submit">Import rows</button>
          <label>
            Excel, a text PDF, or a product photo
            <input
              name="workbook"
              type="file"
              accept=".xlsx,.pdf,.png,.jpg,.jpeg,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/pdf,image/png,image/jpeg"
              onChange={async (event) => {
                const file = event.target.files?.[0];
                event.target.value = "";
                if (!file) return;
                const bytes = new Uint8Array(await file.arrayBuffer());
                let binary = "";
                bytes.forEach((value) => {
                  binary += String.fromCharCode(value);
                });
                try {
                  await api("/api/discovery/imports/xlsx", {
                    method: "POST",
                    body: JSON.stringify({ content_base64: btoa(binary) }),
                  });
                  setView("discovered");
                  load("discovered", query);
                } catch (err) {
                  setError(err instanceof Error ? err.message : "File import failed");
                }
              }}
            />
          </label>
          <p className="muted">A PDF is read only when it contains text. A photo is read only after an OpenAI key is set. Scanned pages and guessed prices are not invented.</p>
        </form>
      </div>
      <div className="row filter-row" role="toolbar" aria-label="Discovery views">
        {VIEWS.map(([id, label]) => (
          <button
            className={view === id ? "button" : "button-secondary"}
            key={id}
            type="button"
            onClick={() => {
              setView(id);
              load(id, query);
            }}
          >
            {label}
          </button>
        ))}
        <Link className="button-secondary" href="/app/products">Open catalog</Link>
      </div>
      {view !== "jobs" && view !== "offers" ? (
        <form
          className="form"
          onSubmit={(event) => {
            event.preventDefault();
            load(view, query);
          }}
        >
          <label>Search<input value={query} onChange={(event) => setQuery(event.target.value)} /></label>
          <button className="button" type="submit">Search</button>
          <button className="button" type="button" disabled={!selected.length} onClick={bulk}>Approve selected</button>
        </form>
      ) : null}
      {view === "jobs" ? (
        <div className="table-wrap panel">
          <table>
            <thead><tr><th>Source</th><th>Status</th><th>Processed</th><th>Failed</th><th>Error</th></tr></thead>
            <tbody>
              {jobs.map((job) => (
                <tr key={job.id}>
                  <td>{job.source_platform}</td>
                  <td>{job.status}</td>
                  <td>{job.processed_count}/{job.total_count}</td>
                  <td>{job.failed_count}</td>
                  <td>{job.error}</td>
                </tr>
              ))}
              {jobs.length === 0 ? <tr><td colSpan={5}>No imports yet.</td></tr> : null}
            </tbody>
          </table>
        </div>
      ) : null}
      {view === "offers" ? (
        <div className="panel">
          {offers.filter(Boolean).map((offer) => (
            <article key={offer!.id}>
              <strong>{offer!.status}</strong>
              <p>{offer!.note}</p>
              <p>{offer!.sale_price_minor != null ? money(offer!.sale_price_minor) : "No calculated sale price"}</p>
            </article>
          ))}
          {offers.length === 0 ? <p>No confirmed active offers.</p> : null}
        </div>
      ) : null}
      {view !== "jobs" && view !== "offers" ? (
        <div className="stack">
          {drafts.map((draft) => (
            <article className="panel" key={draft.id}>
              <label>
                <input
                  type="checkbox"
                  checked={selected.includes(draft.id)}
                  onChange={(event) =>
                    setSelected((current) =>
                      event.target.checked ? [...current, draft.id] : current.filter((id) => id !== draft.id),
                    )
                  }
                />{" "}
                <strong>{draft.name || "Unnamed product"}</strong>
              </label>
              <p>
                {draft.price_minor != null ? money(draft.price_minor) : "Price unknown"}
                {draft.discount_percent != null ? ` · ${draft.discount_percent}%` : ""}
                {draft.category ? ` · ${draft.category}` : ""}
                {" · "}{draft.source_platform}
                {" · "}confidence {draft.confidence}
                {" · "}{draft.catalog_status.replaceAll("_", " ")}
                {" · "}{draft.missing_count} missing
              </p>
              {draft.source_post_url ? <p><a href={draft.source_post_url}>{draft.source_post_url}</a></p> : null}
              <p className="muted">
                {draft.fields.map((field) => `${field.field_name}: ${field.state} (${field.origin})`).join(" · ")}
              </p>
              {draft.offer ? <p>Offer {draft.offer.status}. {draft.offer.note}</p> : null}
              {draft.duplicate ? (
                <p>
                  Possible existing product: {draft.duplicate.product_name} ({draft.duplicate.product_sku}), score {draft.duplicate.score}. {draft.duplicate.reason}
                </p>
              ) : null}
              <div className="row decision-row">
                <button className="button" type="button" onClick={() => act(draft.id, "approve")}>Approve</button>
                <button className="button-secondary" type="button" onClick={() => act(draft.id, "reject")}>Reject</button>
                <button className="button-secondary" type="button" onClick={() => act(draft.id, "out_of_stock")}>Out of stock</button>
                <button className="button-secondary" type="button" onClick={() => act(draft.id, "discontinued")}>Discontinued</button>
                <button className="button-secondary" type="button" onClick={() => act(draft.id, "temporarily_unavailable")}>Temporarily unavailable</button>
                <button className="button-secondary" type="button" onClick={() => act(draft.id, "not_sold")}>Not sold by this business</button>
                {draft.duplicate && draft.duplicate.status === "open" ? (
                  <>
                    <button className="button" type="button" onClick={() => resolve(draft.duplicate!.id, "confirm_existing")}>Already in store</button>
                    <button className="button-secondary" type="button" onClick={() => resolve(draft.duplicate!.id, "update_existing")}>Update empty details</button>
                    <button className="button-secondary" type="button" onClick={() => resolve(draft.duplicate!.id, "separate")}>Create separately</button>
                    <button className="button-secondary" type="button" onClick={() => resolve(draft.duplicate!.id, "unrelated")}>Unrelated</button>
                  </>
                ) : null}
              </div>
              <form
                className="form"
                onSubmit={(event) => {
                  event.preventDefault();
                  const form = new FormData(event.currentTarget);
                  saveField(draft.id, String(form.get("field_name")), String(form.get("value") || ""), String(form.get("decision")));
                }}
              >
                <label>
                  Field
                  <select name="field_name" defaultValue="stock">
                    {draft.fields.map((field) => (
                      <option key={field.field_name} value={field.field_name}>{field.field_name}</option>
                    ))}
                  </select>
                </label>
                <label>Value<input name="value" /></label>
                <label>
                  Decision
                  <select name="decision" defaultValue="confirm">
                    <option value="confirm">Confirm</option>
                    <option value="edit">Edit</option>
                    <option value="unknown">Mark unknown</option>
                  </select>
                </label>
                <button className="button" type="submit">Save field</button>
              </form>
            </article>
          ))}
          {drafts.length === 0 ? <p>No drafts in this view.</p> : null}
        </div>
      ) : null}
    </section>
  );
}
