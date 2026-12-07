"use client";

import { FormEvent, useEffect, useState } from "react";
import { api } from "@/services/api";

type Platform = { id: string; name: string; available: boolean; customer_inbox: boolean; sales?: boolean; note: string };
type Connection = {
  id: string;
  platform: string;
  mode: string;
  status: string;
  display_name: string;
  live: boolean;
  development: boolean;
  otp_linked?: boolean;
};

export default function IntegrationsPage() {
  const [platforms, setPlatforms] = useState<Platform[]>([]);
  const [connections, setConnections] = useState<Connection[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [otpPhone, setOtpPhone] = useState("");
  const [otpCode, setOtpCode] = useState("");
  const [otpStep, setOtpStep] = useState<"start" | "verify">("start");

  function load() {
    api<{ platforms: Platform[]; connections: Connection[] }>("/api/integrations")
      .then((data) => {
        setPlatforms(data.platforms);
        setConnections(data.connections);
      })
      .catch((err: Error) => setError(err.message));
  }

  useEffect(() => {
    load();
  }, []);

  async function connectDev(platform: string) {
    setNotice("");
    setError("");
    try {
      await api("/api/integrations/development", { method: "POST", body: JSON.stringify({ platform }) });
      setNotice("Development simulator connected. This does not send live messages.");
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not connect");
    }
  }

  async function connectLive(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    setError("");
    try {
      await api("/api/integrations/live", {
        method: "POST",
        body: JSON.stringify({
          platform: form.get("platform"),
          external_account_id: form.get("external_account_id"),
          access_token: form.get("access_token"),
          display_name: form.get("display_name") || "",
          app_key: form.get("app_key") || "",
          app_secret: form.get("app_secret") || "",
        }),
      });
      formElement.reset();
      setNotice("Live credentials were stored. Check the connection before treating it as verified.");
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Live connection failed");
    }
  }

  async function startWhatsAppOtp(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setError("");
    setNotice("");
    try {
      const result = await api<{ detail: string; phone: string; otp_code?: string }>("/api/integrations/whatsapp/otp/start", {
        method: "POST",
        body: JSON.stringify({
          display_name: form.get("display_name"),
          phone: form.get("phone"),
        }),
      });
      setOtpPhone(result.phone);
      setOtpCode(result.otp_code || "");
      setOtpStep("verify");
      setNotice(result.otp_code ? `${result.detail} Code: ${result.otp_code}` : result.detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start WhatsApp link");
    }
  }

  async function verifyWhatsAppOtp(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setError("");
    try {
      await api("/api/integrations/whatsapp/otp/verify", {
        method: "POST",
        body: JSON.stringify({
          phone: otpPhone || form.get("phone"),
          otp_code: form.get("otp_code"),
        }),
      });
      setNotice("WhatsApp is linked. AI can use this channel in the simulator until you log out.");
      setOtpStep("start");
      setOtpPhone("");
      setOtpCode("");
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not verify the code");
    }
  }

  async function act(id: string, action: "check" | "disconnect" | "sync-sales" | "whatsapp-logout") {
    setError("");
    try {
      const result = await api<{ imported?: number; called?: boolean }>(`/api/integrations/${id}/${action}`, { method: "POST" });
      if (action === "sync-sales") {
        setNotice(result.called ? `Saved ${result.imported ?? 0} sales from the shop.` : "Development connection: no shop was called and no sales were invented.");
      } else if (action === "whatsapp-logout" || action === "disconnect") {
        setNotice(action === "whatsapp-logout" ? "WhatsApp was logged out of this shop." : "Channel disconnected.");
      }
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Request failed");
    }
  }

  async function simulateInbound(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setError("");
    try {
      const result = await api<{ stored: boolean }>("/api/dev/inbound", {
        method: "POST",
        body: JSON.stringify({
          platform: form.get("platform"),
          external_sender_id: form.get("external_sender_id"),
          text: form.get("text"),
        }),
      });
      setNotice(result.stored ? "Development message stored. It was not sent to Meta." : "Duplicate or ignored.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Simulator failed");
    }
  }

  return (
    <section>
      <h1>Integrations</h1>
      <p className="muted">WhatsApp, Instagram, Messenger, and Telegram connect as inboxes. Daraz, AliExpress, Shopify, TikTok Shop, and Temu connect for sales records. A development connection does not call the shop. Live sync stores the totals the shop already charged and does not change your local stock.</p>
      {error ? <p className="error">{error}</p> : null}
      {notice ? <p>{notice}</p> : null}
      <div className="cards">
        {platforms.map((platform) => (
          <article className="panel" key={platform.id}>
            <h2>{platform.name}</h2>
            <p className="tiny">{platform.note}</p>
            {platform.available ? (
              <button className="button-secondary" type="button" onClick={() => connectDev(platform.id)}>Use development simulator</button>
            ) : <span className="pill">No public order or inbox API</span>}
          </article>
        ))}
      </div>
      <h2>Connections</h2>
      <div className="table-wrap">
        <table>
          <thead><tr><th>Channel</th><th>Mode</th><th>Status</th><th></th></tr></thead>
          <tbody>
            {connections.map((row) => (
              <tr key={row.id}>
                <td>{row.display_name || row.platform}</td>
                <td>{row.otp_linked ? "otp linked" : row.development ? "development" : row.mode}{row.live ? " · live" : ""}</td>
                <td>{row.status}</td>
                <td>
                  {platforms.find((item) => item.id === row.platform)?.sales ? (
                    <button className="button-secondary" type="button" onClick={() => act(row.id, "sync-sales")}>Sync sales</button>
                  ) : null}{" "}
                  <button className="button-secondary" type="button" onClick={() => act(row.id, "check")}>Check</button>{" "}
                  {row.otp_linked ? (
                    <button className="button danger" type="button" onClick={() => act(row.id, "whatsapp-logout")}>Log out WhatsApp</button>
                  ) : (
                    <button className="button danger" type="button" onClick={() => act(row.id, "disconnect")}>Disconnect</button>
                  )}
                </td>
              </tr>
            ))}
            {connections.length === 0 ? <tr><td colSpan={4}>No connections.</td></tr> : null}
          </tbody>
        </table>
      </div>
      <div className="cards" style={{ marginTop: 16 }}>
        <form className="form panel" onSubmit={otpStep === "start" ? startWhatsAppOtp : verifyWhatsAppOtp}>
          <h2>Connect WhatsApp with OTP</h2>
          <p className="tiny">Enter your name and WhatsApp number with country code. When OpenClaw is running with WhatsApp linked, the code is sent to that phone. Otherwise the code is shown here. After verify, AI is linked. Use Log out WhatsApp to disconnect.</p>
          {otpStep === "start" ? (
            <>
              <label>Name<input name="display_name" required minLength={2} maxLength={120} placeholder="Shop owner name" /></label>
              <label>WhatsApp number<input name="phone" required minLength={8} maxLength={32} placeholder="923001234567" /></label>
              <button className="button" type="submit">Send code</button>
            </>
          ) : (
            <>
              <label>WhatsApp number<input name="phone" value={otpPhone} readOnly /></label>
              <label>OTP code<input name="otp_code" required minLength={6} maxLength={6} defaultValue={otpCode} /></label>
              <button className="button" type="submit">Verify and connect</button>
              <button className="button-secondary" type="button" onClick={() => { setOtpStep("start"); setOtpCode(""); setNotice(""); }}>Start over</button>
            </>
          )}
        </form>
        <form className="form panel" onSubmit={connectLive}>
          <h2>Save live credentials</h2>
          <label>Platform
            <select name="platform" defaultValue="whatsapp">
              {platforms.filter((item) => item.available).map((item) => (
                <option key={item.id} value={item.id}>{item.name}</option>
              ))}
            </select>
          </label>
          <label>Account id<input name="external_account_id" required /></label>
          <label>Access token<input name="access_token" type="password" required /></label>
          <label>App key<input name="app_key" /></label>
          <label>App secret<input name="app_secret" type="password" /></label>
          <label>Display name<input name="display_name" /></label>
          <button className="button" type="submit">Save</button>
        </form>
        <form className="form panel" onSubmit={simulateInbound}>
          <h2>Development inbound message</h2>
          <label>Platform
            <select name="platform" defaultValue="whatsapp">
              <option value="whatsapp">WhatsApp</option>
              <option value="instagram">Instagram</option>
            </select>
          </label>
          <label>Sender id<input name="external_sender_id" required minLength={3} /></label>
          <label>Message<textarea name="text" required /></label>
          <button className="button" type="submit">Store test message</button>
        </form>
      </div>
    </section>
  );
}
