"use client";

import { FormEvent, useState } from "react";
import Link from "next/link";
import { api } from "../../services/api";

export default function RegisterPage() {
  const [error, setError] = useState("");

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    try {
      await api("/api/auth/register", {
        method: "POST",
        body: JSON.stringify({
          full_name: form.get("full_name"),
          email: form.get("email"),
          password: form.get("password"),
        }),
      });
      window.location.assign("/app");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Registration failed");
    }
  }

  return (
    <main className="marketing">
      <form className="form panel" onSubmit={onSubmit}>
        <h1>Create your account</h1>
        <label>Full name<input name="full_name" required minLength={2} /></label>
        <label>Email<input name="email" type="email" required /></label>
        <label>Password<input name="password" type="password" required minLength={10} /></label>
        {error ? <p className="error">{error}</p> : null}
        <button className="button" type="submit">Register</button>
        <Link href="/login">Already registered?</Link>
      </form>
    </main>
  );
}
