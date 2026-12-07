"use client";

import { FormEvent, useState } from "react";
import Link from "next/link";
import { api } from "../../services/api";

export default function ForgotPage() {
  const [message, setMessage] = useState("");
  const [resetUrl, setResetUrl] = useState("");
  const [error, setError] = useState("");

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setError("");
    setResetUrl("");
    try {
      const result = await api<{ detail: string; reset_url?: string }>("/api/auth/forgot-password", {
        method: "POST",
        body: JSON.stringify({ email: form.get("email") }),
      });
      setMessage(result.detail);
      setResetUrl(result.reset_url || "");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not send the reset link");
    }
  }

  return (
    <main className="marketing">
      <form className="form panel" onSubmit={onSubmit}>
        <h1>Reset your password</h1>
        <p className="muted">Enter the exact email on the account. The link is emailed when mail is configured. On this computer, with no mail server, the link appears below.</p>
        <label>Email<input name="email" type="email" required /></label>
        {message ? <p>{message}</p> : null}
        {resetUrl ? <p><a href={resetUrl}>Choose a new password</a></p> : null}
        {error ? <p className="error">{error}</p> : null}
        <button className="button" type="submit">Send reset link</button>
        <Link href="/login">Back to sign in</Link>
      </form>
    </main>
  );
}
