"use client";

import { FormEvent, useEffect, useState } from "react";
import Link from "next/link";
import { api, money, shortId, when } from "@/services/api";

type Order = {
  id: string;
  customer_name: string;
  total_minor: number;
  currency: string;
  payment_status: string;
  order_status: string;
  created_at: string;
};

type Customer = { id: string; display_name: string };
type Product = { id: string; name: string };
type PickOption = { id: string; label: string };

const STATUSES = ["pending", "awaiting_confirmation", "confirmed", "processing", "dispatched", "delivered", "cancelled"];

function SearchPick({
  label,
  name,
  placeholder,
  options,
  query,
  selectedId,
  onQuery,
  onSelect,
}: {
  label: string;
  name: string;
  placeholder: string;
  options: PickOption[];
  query: string;
  selectedId: string;
  onQuery: (value: string) => void;
  onSelect: (id: string) => void;
}) {
  const needle = query.trim().toLowerCase();
  const matches = needle
    ? options.filter((item) => item.label.toLowerCase().includes(needle)).slice(0, 8)
    : [];
  const selected = options.find((item) => item.id === selectedId);

  return (
    <div className="search-pick">
      <label>
        {label}
        <input
          value={selected ? selected.label : query}
          onChange={(event) => {
            onSelect("");
            onQuery(event.target.value);
          }}
          placeholder={placeholder}
          autoComplete="off"
          aria-label={label}
        />
      </label>
      <input type="hidden" name={name} value={selectedId} />
      {needle && !selected ? (
        <div className="search-results">
          {matches.length === 0 ? <p className="tiny muted">No matches.</p> : null}
          {matches.map((item) => (
            <button
              key={item.id}
              className="search-hit"
              type="button"
              onClick={() => {
                onSelect(item.id);
                onQuery("");
              }}
            >
              {item.label}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}

export default function OrdersPage() {
  const [rows, setRows] = useState<Order[]>([]);
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [products, setProducts] = useState<Product[]>([]);
  const [customerQuery, setCustomerQuery] = useState("");
  const [productQuery, setProductQuery] = useState("");
  const [customerId, setCustomerId] = useState("");
  const [productId, setProductId] = useState("");
  const [error, setError] = useState("");

  function load() {
    Promise.all([
      api<Order[]>("/api/orders"),
      api<Customer[]>("/api/customers"),
      api<Product[]>("/api/products"),
    ])
      .then(([orders, people, catalog]) => {
        setRows(orders);
        setCustomers(people);
        setProducts(catalog);
      })
      .catch((err: Error) => setError(err.message));
  }

  useEffect(() => {
    load();
  }, []);

  async function createOrder(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    if (!customerId || !productId) {
      setError("Search and choose a customer and a product.");
      return;
    }
    try {
      await api("/api/orders", {
        method: "POST",
        body: JSON.stringify({
          customer_id: customerId,
          delivery_area: form.get("delivery_area"),
          delivery_address: form.get("delivery_address"),
          customer_phone: form.get("customer_phone"),
          idempotency_key: crypto.randomUUID(),
          order_status: "confirmed",
          lines: [{ product_id: productId, quantity: Number(form.get("quantity")) }],
        }),
      });
      formElement.reset();
      setCustomerQuery("");
      setProductQuery("");
      setCustomerId("");
      setProductId("");
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the order");
    }
  }

  async function setStatus(id: string, order_status: string) {
    try {
      await api(`/api/orders/${id}/status`, { method: "PATCH", body: JSON.stringify({ order_status }) });
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update the order");
    }
  }

  return (
    <section className="split">
      <div>
        <h1>Orders</h1>
        {error ? <p className="error">{error}</p> : null}
        <div className="table-wrap">
          <table>
            <thead><tr><th>Order</th><th>Customer</th><th>Total</th><th>Status</th></tr></thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id}>
                  <td>
                    <Link href={`/app/orders/${row.id}`}>{shortId(row.id)}</Link>
                    <div className="tiny muted">{when(row.created_at)}</div>
                  </td>
                  <td>{row.customer_name}</td>
                  <td>{money(row.total_minor, row.currency)}<div className="tiny">{row.payment_status}</div></td>
                  <td>
                    <select value={row.order_status} onChange={(event) => setStatus(row.id, event.target.value)}>
                      {STATUSES.map((status) => <option key={status} value={status}>{status}</option>)}
                    </select>
                  </td>
                </tr>
              ))}
              {rows.length === 0 ? <tr><td colSpan={4}>No orders yet.</td></tr> : null}
            </tbody>
          </table>
        </div>
      </div>
      <form className="form panel" onSubmit={createOrder}>
        <h2>Create an order</h2>
        <p className="tiny muted">The server calculates the total from the catalog and delivery rules.</p>
        <SearchPick
          label="Customer"
          name="customer_id"
          placeholder="Search customers"
          options={customers.map((item) => ({ id: item.id, label: item.display_name }))}
          query={customerQuery}
          selectedId={customerId}
          onQuery={setCustomerQuery}
          onSelect={setCustomerId}
        />
        <SearchPick
          label="Product"
          name="product_id"
          placeholder="Search products"
          options={products.map((item) => ({ id: item.id, label: item.name }))}
          query={productQuery}
          selectedId={productId}
          onQuery={setProductQuery}
          onSelect={setProductId}
        />
        <label>Quantity<input name="quantity" type="number" min={1} max={100} defaultValue={1} required /></label>
        <label>Delivery area<input name="delivery_area" required placeholder="Karachi" /></label>
        <label>Address<textarea name="delivery_address" required minLength={3} /></label>
        <label>Phone<input name="customer_phone" required minLength={8} /></label>
        <button className="button" type="submit">Save order</button>
      </form>
    </section>
  );
}
