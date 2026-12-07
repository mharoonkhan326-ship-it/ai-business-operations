"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

const ROOTS = new Set(["/", "/login", "/register", "/app"]);

function parentPath(path: string) {
  if (path.startsWith("/app/orders/")) return "/app/orders";
  if (path.startsWith("/app/customers/")) return "/app/customers";
  if (path.startsWith("/app/conversations/")) return "/app/inbox";
  if (path.startsWith("/app/")) return "/app";
  if (path.startsWith("/reset-password") || path.startsWith("/forgot") || path.startsWith("/verify-email")) return "/login";
  return "/";
}

export default function ScreenBar() {
  const path = usePathname();
  const [theme, setTheme] = useState<"light" | "dark">("light");

  useEffect(() => {
    const stop = (window as Window & { __stopCursorRefStrip?: () => void }).__stopCursorRefStrip;
    if (stop) stop();
    const saved = window.localStorage.getItem("aiops-theme");
    const next = saved === "dark" || saved === "light"
      ? saved
      : window.matchMedia("(prefers-color-scheme: dark)").matches
        ? "dark"
        : "light";
    setTheme(next);
    document.documentElement.dataset.theme = next;
  }, []);

  function choose(next: "light" | "dark") {
    setTheme(next);
    document.documentElement.dataset.theme = next;
    window.localStorage.setItem("aiops-theme", next);
  }

  return (
    <div className="screen-bar">
      {ROOTS.has(path) ? <span /> : (
        <Link className="button-secondary" href={parentPath(path)}>Back</Link>
      )}
      <div className="row">
        <button className={theme === "light" ? "button" : "button-secondary"} type="button" onClick={() => choose("light")}>Light</button>
        <button className={theme === "dark" ? "button" : "button-secondary"} type="button" onClick={() => choose("dark")}>Dark</button>
      </div>
    </div>
  );
}
