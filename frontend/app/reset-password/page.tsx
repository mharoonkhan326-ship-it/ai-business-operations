"use client";

import { FormEvent, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { api } from "../../services/api";

function ResetForm() {
  const params = useSearchParams();
  const token = params.get("token") || "";
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const password = String(form.get("password") || "");
    if (password !== String(form.get("confirm") || "")) {
      setError("The two passwords do not match.");
      return;
    }
    setError("");
    try {
      const result = await api<{ detail: string }>("/api/auth/reset-password", {
        method: "POST",
        body: JSON.stringify({ token, password }),
      });
      setMessage(result.detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not reset the password");
    }
  }

  return (
    <form className="form panel" onSubmit={onSubmit}>
      <h1>Choose a new password</h1>
      {token ? null : <p className="error">This page needs the token from the reset email.</p>}
      <label>New password<input name="password" type="password" required minLength={10} /></label>
      <label>Confirm password<input name="confirm" type="password" required minLength={10} /></label>
      {message ? <p>{message}</p> : null}
      {error ? <p className="error">{error}</p> : null}
      <button className="button" type="submit" disabled={!token}>Update password</button>
      <Link href="/login">Sign in</Link>
    </form>
  );
}

export default function ResetPasswordPage() {
  return (
    <main className="marketing">
      <Suspense fallback={<p className="muted">Loading…</p>}>
        <ResetForm />
      </Suspense>
    </main>
  );
}
