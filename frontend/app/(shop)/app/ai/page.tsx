"use client";

import { FormEvent, useEffect, useState } from "react";
import Link from "next/link";
import { api } from "@/services/api";

type Reply = {
  conversation_id: string;
  reply: string;
  order_id: string | null;
  handover: boolean;
  provider: string;
  live_provider: boolean;
  development: boolean;
};

type LanguageSettings = {
  auto_detect: boolean;
  reply_in_customer_language: boolean;
  fallback_language: string;
  dashboard_language: string;
  show_owner_translation: boolean;
  tone: string;
  voice_understanding: boolean;
  voice_replies: boolean;
  typo_tolerance: boolean;
  clarify_uncertain_products: boolean;
  custom_greeting: string;
  custom_closing: string;
  response_length?: string;
};

type Business = {
  ai_enabled: boolean;
  human_handover_enabled: boolean;
  ai_instructions: string;
  return_policy: string;
  exchange_policy: string;
  cancellation_policy: string;
  language_settings: LanguageSettings;
};

export default function AiPage() {
  const [business, setBusiness] = useState<Business | null>(null);
  const [thread, setThread] = useState<string | null>(null);
  const [last, setLast] = useState<Reply | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api<Business>("/api/business").then(setBusiness).catch((err: Error) => setError(err.message));
  }, []);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    try {
      const updated = await api<Business>("/api/business", {
        method: "PATCH",
        body: JSON.stringify({
          ai_enabled: form.get("ai_enabled") === "on",
          human_handover_enabled: form.get("human_handover_enabled") === "on",
          ai_instructions: form.get("ai_instructions"),
          return_policy: form.get("return_policy"),
          exchange_policy: form.get("exchange_policy"),
          cancellation_policy: form.get("cancellation_policy"),
        }),
      });
      setBusiness(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save settings");
    }
  }

  async function saveLanguage(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!business) return;
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    try {
      const updated = await api<Business>("/api/business", {
        method: "PATCH",
        body: JSON.stringify({
          language_settings: {
            ...business.language_settings,
            auto_detect: form.get("auto_detect") === "on",
            reply_in_customer_language: form.get("reply_in_customer_language") === "on",
            show_owner_translation: form.get("show_owner_translation") === "on",
            voice_understanding: form.get("voice_understanding") === "on",
            tone: form.get("tone"),
            fallback_language: form.get("fallback_language"),
            dashboard_language: form.get("dashboard_language"),
            custom_greeting: form.get("custom_greeting") || "",
            custom_closing: form.get("custom_closing") || "",
            response_length: form.get("response_length") || "standard",
          },
        }),
      });
      setBusiness(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save language settings");
    }
  }

  async function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    try {
      const reply = await api<Reply>("/api/ai/simulate", {
        method: "POST",
        body: JSON.stringify({ message: form.get("message"), conversation_id: thread }),
      });
      setThread(reply.conversation_id);
      setLast(reply);
      formElement.reset();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Simulation failed");
    }
  }

  return (
    <section className="grid">
      <form className="form panel" onSubmit={save}>
        <h1>AI settings</h1>
        {error ? <p className="error">{error}</p> : null}
        {business ? (
          <>
            <label><span><input name="ai_enabled" type="checkbox" defaultChecked={business.ai_enabled} /> Assistant enabled</span></label>
            <label><span><input name="human_handover_enabled" type="checkbox" defaultChecked={business.human_handover_enabled} /> Allow human handover</span></label>
            <label>Instructions<textarea name="ai_instructions" defaultValue={business.ai_instructions} /></label>
            <label>Return policy<textarea name="return_policy" defaultValue={business.return_policy} /></label>
            <label>Exchange policy<textarea name="exchange_policy" defaultValue={business.exchange_policy} /></label>
            <label>Cancellation policy<textarea name="cancellation_policy" defaultValue={business.cancellation_policy} /></label>
            <button className="button" type="submit">Save</button>
          </>
        ) : <p className="muted">Loading…</p>}
      </form>
      <form className="form panel" onSubmit={saveLanguage}>
        <h2>Languages and voice</h2>
        <p className="tiny muted">The catalog can stay in your language. Customers are answered in theirs. Prices are not translated.</p>
        {business ? (
          <>
            <label><span><input name="auto_detect" type="checkbox" defaultChecked={business.language_settings.auto_detect} /> Detect the customer language automatically</span></label>
            <label><span><input name="reply_in_customer_language" type="checkbox" defaultChecked={business.language_settings.reply_in_customer_language} /> Reply in the customer language</span></label>
            <label><span><input name="show_owner_translation" type="checkbox" defaultChecked={business.language_settings.show_owner_translation} /> Show an owner translation beside the original</span></label>
            <label><span><input name="voice_understanding" type="checkbox" defaultChecked={business.language_settings.voice_understanding} /> Accept voice messages when speech recognition is configured</span></label>
            <label>Tone
              <select name="tone" defaultValue={business.language_settings.tone}>
                {["professional", "friendly", "premium", "casual", "concise", "formal", "sales", "support"].map((tone) => <option key={tone} value={tone}>{tone}</option>)}
              </select>
            </label>
            <label>Fallback language<input name="fallback_language" defaultValue={business.language_settings.fallback_language} maxLength={16} /></label>
            <label>Dashboard language<input name="dashboard_language" defaultValue={business.language_settings.dashboard_language} maxLength={16} /></label>
            <label>Response length
              <select name="response_length" defaultValue={business.language_settings.response_length || "standard"}>
                <option value="standard">Standard</option>
                <option value="short">Short, without the extra greeting</option>
              </select>
            </label>
            <label>Greeting<textarea name="custom_greeting" defaultValue={business.language_settings.custom_greeting} /></label>
            <label>Closing<textarea name="custom_closing" defaultValue={business.language_settings.custom_closing} /></label>
            <button className="button" type="submit">Save language settings</button>
          </>
        ) : null}
      </form>
      <form className="form panel" onSubmit={ask}>
        <h2>Dashboard test chat</h2>
        <p className="tiny muted">This is not a WhatsApp or Instagram message. Prices come from the catalog.</p>
        <label>Customer message<textarea name="message" required /></label>
        <button className="button" type="submit">Send</button>
        {last ? (
          <div>
            <p>{last.reply}</p>
            <p className="tiny muted">
              Provider: {last.provider}{last.live_provider ? " (live)" : " (not a live model call)"}
              {last.handover ? " · handed to a person" : ""}
            </p>
            <p><Link href={`/app/conversations/${last.conversation_id}`}>Open conversation</Link></p>
            {last.order_id ? <p><Link href={`/app/orders/${last.order_id}`}>Open order</Link></p> : null}
          </div>
        ) : null}
      </form>
    </section>
  );
}
