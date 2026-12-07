import json

path = "/home/node/.openclaw/openclaw.json"
with open(path, encoding="utf-8") as handle:
    cfg = json.load(handle)

whatsapp = cfg.setdefault("channels", {}).setdefault("whatsapp", {})
whatsapp["enabled"] = True
whatsapp["dmPolicy"] = "allowlist"
# Placeholder only. Keep the real number in the local gateway config, not in git.
whatsapp["allowFrom"] = ["+923000000001"]
whatsapp["groupPolicy"] = "disabled"
whatsapp.pop("selfChatMode", None)

plugins = cfg.setdefault("plugins", {}).setdefault("entries", {})
silence = plugins.setdefault("aiops-silence", {})
silence["enabled"] = False

hooks = cfg.setdefault("hooks", {}).setdefault("internal", {}).setdefault("entries", {})
forward = hooks.setdefault("aiops-forward", {})
forward["enabled"] = False

with open(path, "w", encoding="utf-8") as handle:
    json.dump(cfg, handle, indent=2)
    handle.write("\n")

print("project1-personal-restored")
