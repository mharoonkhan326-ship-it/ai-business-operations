"use client";

import { FormEvent, useState } from "react";
import Link from "next/link";
import { api, clearBusiness, selectBusiness, type BusinessCard } from "../../services/api";

export default function LoginPage() {
  const [error, setError] = useState("");

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    try {
      const result = await api<{ businesses: BusinessCard[] }>("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email: form.get("email"), password: form.get("password") }),
      });
      if (result.businesses[0]) selectBusiness(result.businesses[0].id);
      else clearBusiness();
      window.location.assign("/app");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign in failed");
    }
  }

  return (
    <main className="marketing">
      <form className="form panel" onSubmit={onSubmit}>
        <h1>Sign in</h1>
        <label>Email<input name="email" type="email" required /></label>
        <label>Password<input name="password" type="password" required /></label>
        {error ? <p className="error">{error}</p> : null}
        <button className="button" type="submit">Sign in</button>
        <Link href="/forgot">Forgot your password?</Link>
        <Link href="/register">Need an account?</Link>
      </form>
    </main>
  );
}
