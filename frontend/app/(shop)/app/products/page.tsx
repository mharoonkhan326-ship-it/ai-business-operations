"use client";

import { FormEvent, useEffect, useState } from "react";
import { api, money } from "@/services/api";

type Product = {
  id: string;
  name: string;
  sku: string;
  category: string;
  price_minor: number;
  stock_quantity: number;
  is_available: boolean;
  catalog_status?: string;
  variants: { name: string; stock_quantity: number }[];
};

export default function ProductsPage() {
  const [rows, setRows] = useState<Product[]>([]);
  const [error, setError] = useState("");

  function load() {
    api<Product[]>("/api/products").then(setRows).catch((err: Error) => setError(err.message));
  }

  useEffect(() => {
    load();
  }, []);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    const price = Number(form.get("price"));
    const stock = Number(form.get("stock"));
    try {
      await api("/api/products", {
        method: "POST",
        body: JSON.stringify({
          name: form.get("name"),
          description: form.get("description") || "",
          sku: form.get("sku"),
          category: form.get("category") || "",
          price_minor: Math.round(price * 100),
          stock_quantity: stock,
          is_available: true,
        }),
      });
      formElement.reset();
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the product");
    }
  }

  async function remove(id: string) {
    if (!window.confirm("Delete this product?")) return;
    try {
      await api(`/api/products/${id}?confirm=true`, { method: "DELETE" });
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete the product");
    }
  }

  return (
    <section className="split">
      <div>
        <h1>Products</h1>
        {error ? <p className="error">{error}</p> : null}
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th>Name</th><th>SKU</th><th>Price</th><th>Stock</th><th>Status</th><th></th></tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id}>
                  <td>{row.name}<div className="tiny muted">{row.category}</div></td>
                  <td>{row.sku}</td>
                  <td>{money(row.price_minor)}</td>
                  <td>{row.variants.length ? row.variants.map((item) => `${item.name}: ${item.stock_quantity}`).join(", ") : row.stock_quantity}</td>
                  <td>{(row.catalog_status || "active").replaceAll("_", " ")}</td>
                  <td><button className="button danger" type="button" onClick={() => remove(row.id)}>Delete</button></td>
                </tr>
              ))}
              {rows.length === 0 ? <tr><td colSpan={6}>No products yet.</td></tr> : null}
            </tbody>
          </table>
        </div>
      </div>
      <form className="form panel" onSubmit={onSubmit}>
        <h2>Add a product</h2>
        <label>Name<input name="name" required /></label>
        <label>SKU<input name="sku" required /></label>
        <label>Category<input name="category" /></label>
        <label>Price<input name="price" type="number" min="0" step="0.01" required /></label>
        <label>Stock<input name="stock" type="number" min="0" defaultValue={0} required /></label>
        <label>Description<textarea name="description" /></label>
        <button className="button" type="submit">Save product</button>
      </form>
    </section>
  );
}
