"use client";

import { FormEvent, Suspense, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { api } from "../../services/api";

function VerifyForm() {
  const params = useSearchParams();
  const token = params.get("token") || "";
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    try {
      const result = await api<{ detail: string }>("/api/auth/verify-email", {
        method: "POST",
        body: JSON.stringify({ token }),
      });
      setMessage(result.detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not verify the email");
    }
  }

  return (
    <form className="form panel" onSubmit={onSubmit}>
      <h1>Verify your email</h1>
      {token ? null : <p className="error">This page needs the token from the verification email.</p>}
      {message ? <p>{message}</p> : null}
      {error ? <p className="error">{error}</p> : null}
      <button className="button" type="submit" disabled={!token || Boolean(message)}>Verify</button>
      <Link href="/login">Sign in</Link>
    </form>
  );
}

export default function VerifyEmailPage() {
  return (
    <main className="marketing">
      <Suspense fallback={<p className="muted">Loading…</p>}>
        <VerifyForm />
      </Suspense>
    </main>
  );
}
