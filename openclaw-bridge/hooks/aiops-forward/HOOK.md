---
name: aiops-forward
description: Forward inbound WhatsApp messages to the AI Ops OpenClaw webhook
metadata:
  {
    "openclaw":
      {
        "emoji": "↪️",
        "events": ["message:received"],
      },
  }
---

# AI Ops forward

Posts accepted WhatsApp inbound events to AI Ops so the shop assistant can reply.
Does not send a chat reply itself. Pair with the `aiops-silence` plugin so OpenClaw
does not also answer with its own agent.
