import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";

const DEFAULT_URL = "http://host.docker.internal:8000/api/webhooks/openclaw";

function isAgentNoise(text) {
  const folded = String(text || "").toLowerCase();
  return (
    folded.includes("no_reply") ||
    folded.includes("did not produce a visible reply") ||
    folded.includes("couldn't produce or deliver a reply") ||
    folded.includes("i have noted the current time for reference")
  );
}

function turnText(event, ctx) {
  return String(event?.cleanedBody || event?.content || event?.body || ctx?.content || "").trim();
}

function turnChannel(event, ctx) {
  return String(ctx?.channel || ctx?.messageProvider || event?.channel || "").toLowerCase();
}

async function forwardToShop(event, ctx) {
  const channelId = turnChannel(event, ctx);
  if (!channelId.startsWith("whatsapp")) {
    return;
  }
  const content = turnText(event, ctx);
  if (!content || isAgentNoise(content)) {
    return;
  }
  const url = String(process.env.AIOPS_OPENCLAW_WEBHOOK_URL || DEFAULT_URL).trim();
  const token = String(process.env.AIOPS_OPENCLAW_WEBHOOK_SECRET || "").trim();
  if (!url || !token) {
    console.warn("[aiops-silence] missing AIOPS_OPENCLAW_WEBHOOK_URL or AIOPS_OPENCLAW_WEBHOOK_SECRET");
    return;
  }
  const sender = String(ctx?.senderId || ctx?.senderE164 || ctx?.chatId || event?.from || "").trim();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 20000);
  try {
    const response = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({
        channelId: "whatsapp",
        from: sender,
        content,
        messageId: event?.messageId || ctx?.messageId,
        timestamp: event?.timestamp || ctx?.timestamp,
        metadata: {
          senderId: sender,
          senderE164: sender,
          senderName: ctx?.senderName || "",
        },
      }),
      signal: controller.signal,
    });
    if (!response.ok) {
      console.warn(`[aiops-silence] shop returned ${response.status}`);
    }
  } catch (error) {
    console.warn(`[aiops-silence] shop forward failed: ${error?.message || error}`);
  } finally {
    clearTimeout(timer);
  }
}

/**
 * The shop answers from its product catalog. OpenClaw must not invent a price,
 * and it must not send the empty-turn error either.
 */
export default definePluginEntry({
  id: "aiops-silence",
  name: "AI Ops Silence",
  description: "Forward WhatsApp to the shop catalog and block OpenClaw's own reply.",
  register(api) {
    api.on("before_agent_reply", async (event, ctx) => {
      await forwardToShop(event, ctx);
      return { handled: true };
    });
    api.on("message_sending", (event) => {
      if (isAgentNoise(event?.content)) {
        return { cancel: true, cancelReason: "aiops-silence" };
      }
    });
  },
});
