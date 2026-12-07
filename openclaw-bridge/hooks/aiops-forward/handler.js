const DEFAULT_URL = "http://host.docker.internal:8000/api/webhooks/openclaw";

function isOwnOutbound(text) {
  const folded = String(text || "").trim().toLowerCase();
  if (!folded) {
    return true;
  }
  if (folded.startsWith("ai ops verification code:")) {
    return true;
  }
  if (folded.includes("no_reply") || folded.includes("i have noted the current time for reference")) {
    return true;
  }
  return false;
}

export default async function handler(event) {
  const ctx = event?.context || {};
  const channelId = String(ctx.channelId || "").toLowerCase();
  if (channelId && channelId !== "whatsapp") {
    return;
  }
  const content = String(ctx.content || "").trim();
  if (isOwnOutbound(content)) {
    return;
  }
  const meta = ctx.metadata && typeof ctx.metadata === "object" ? ctx.metadata : {};

  const url = String(process.env.AIOPS_OPENCLAW_WEBHOOK_URL || DEFAULT_URL).trim();
  const token = String(process.env.AIOPS_OPENCLAW_WEBHOOK_SECRET || "").trim();
  if (!url || !token) {
    console.warn("[aiops-forward] missing AIOPS_OPENCLAW_WEBHOOK_URL or AIOPS_OPENCLAW_WEBHOOK_SECRET");
    return;
  }

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({
        channelId: channelId || "whatsapp",
        from: ctx.from,
        content,
        messageId: ctx.messageId,
        conversationId: ctx.conversationId,
        timestamp: ctx.timestamp,
        accountId: ctx.accountId,
        metadata: meta,
        fromMe: meta.fromMe === true,
      }),
      signal: controller.signal,
    });
    if (!response.ok) {
      console.warn(`[aiops-forward] AI Ops returned ${response.status}`);
    }
  } catch (error) {
    console.warn(`[aiops-forward] forward failed: ${error?.message || error}`);
  } finally {
    clearTimeout(timer);
  }
}
