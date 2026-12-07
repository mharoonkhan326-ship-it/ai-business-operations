"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, money, shortId, when } from "@/services/api";

type MonthOption = { month: string; label: string };
type Report = {
  month: string;
  period_label: string;
  currency: string;
  summary: {
    order_count: number;
    unpaid_count: number;
    delivered_count: number;
    paid_revenue_minor: number;
    customer_count: number;
  };
  customers: { id: string; display_name: string; order_count: number; paid_revenue_minor: number }[];
  orders: {
    id: string;
    customer_id: string;
    customer_name: string;
    total_minor: number;
    payment_status: string;
    order_status: string;
    channel: string;
    created_at: string;
  }[];
};

export default function ReportsPage() {
  const [months, setMonths] = useState<MonthOption[]>([]);
  const [month, setMonth] = useState("");
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api<{ months: MonthOption[] }>("/api/reports/months")
      .then((data) => {
        setMonths(data.months);
        if (data.months[0]) setMonth(data.months[0].month);
      })
      .catch((err: Error) => setError(err.message));
  }, []);

  useEffect(() => {
    if (!month) return;
    let current = true;
    setError("");
    api<Report>(`/api/reports?month=${encodeURIComponent(month)}`)
      .then((data) => {
        if (!current) return;
        setReport(data);
      })
      .catch((err: Error) => {
        if (!current) return;
        setError(err.message);
      });
    return () => {
      current = false;
    };
  }, [month]);

  return (
    <section>
      <h1>Reports</h1>
      <p className="muted">Open any month for orders, customers, and paid revenue. The overview uses the current month only.</p>
      {error ? <p className="error">{error}</p> : null}
      <div className="row filter-row">
        <label>
          Month
          <select value={month} onChange={(event) => setMonth(event.target.value)} disabled={!months.length}>
            {months.map((item) => (
              <option key={item.month} value={item.month}>{item.label}</option>
            ))}
          </select>
        </label>
      </div>
      {report ? (
        <>
          <h2>{report.period_label}</h2>
          <div className="stats">
            <article className="panel stat"><span className="muted">Orders</span><strong>{report.summary.order_count}</strong></article>
            <article className="panel stat"><span className="muted">Customers</span><strong>{report.summary.customer_count}</strong></article>
            <article className="panel stat"><span className="muted">Unpaid</span><strong>{report.summary.unpaid_count}</strong></article>
            <article className="panel stat"><span className="muted">Delivered</span><strong>{report.summary.delivered_count}</strong></article>
            <article className="panel stat"><span className="muted">Paid revenue</span><strong>{money(report.summary.paid_revenue_minor, report.currency)}</strong></article>
          </div>
          <h2>Customers</h2>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Customer</th>
                  <th>Orders</th>
                  <th>Paid revenue</th>
                </tr>
              </thead>
              <tbody>
                {report.customers.map((row) => (
                  <tr key={row.id}>
                    <td><Link href={`/app/customers/${row.id}`}>{row.display_name}</Link></td>
                    <td>{row.order_count}</td>
                    <td>{money(row.paid_revenue_minor, report.currency)}</td>
                  </tr>
                ))}
                {report.customers.length === 0 ? <tr><td colSpan={3}>No customers ordered in this month.</td></tr> : null}
              </tbody>
            </table>
          </div>
          <h2>Orders</h2>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Order</th>
                  <th>Customer</th>
                  <th>Total</th>
                  <th>Payment</th>
                  <th>Status</th>
                  <th>Channel</th>
                  <th>When</th>
                </tr>
              </thead>
              <tbody>
                {report.orders.map((row) => (
                  <tr key={row.id}>
                    <td><Link href={`/app/orders/${row.id}`}>{shortId(row.id)}</Link></td>
                    <td><Link href={`/app/customers/${row.customer_id}`}>{row.customer_name}</Link></td>
                    <td>{money(row.total_minor, report.currency)}</td>
                    <td>{row.payment_status}</td>
                    <td>{row.order_status}</td>
                    <td>{row.channel}</td>
                    <td>{when(row.created_at)}</td>
                  </tr>
                ))}
                {report.orders.length === 0 ? <tr><td colSpan={7}>No orders in this month.</td></tr> : null}
              </tbody>
            </table>
          </div>
        </>
      ) : null}
    </section>
  );
}
