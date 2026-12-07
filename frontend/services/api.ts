const configuredApiUrl = process.env.NEXT_PUBLIC_API_URL;
export const API_URL = configuredApiUrl ? configuredApiUrl : "";
const REQUEST_MS = 12_000;

export type BusinessCard = { id: string; name: string; role: string };

export function money(minor: number, currency = "PKR") {
  const amount = (minor / 100).toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${currency} ${amount}`;
}

export function shortId(value: string) {
  return value.slice(0, 8);
}

export function when(value: string) {
  return new Date(value).toLocaleString();
}

function readCookie(name: string) {
  const row = document.cookie.split("; ").find((item) => item.startsWith(`${name}=`));
  return row ? decodeURIComponent(row.split("=").slice(1).join("=")) : "";
}

export function selectedBusiness() {
  if (typeof window === "undefined") return "";
  return window.localStorage.getItem("aiops_business") || "";
}

export function selectBusiness(id: string) {
  window.localStorage.setItem("aiops_business", id);
}

export function clearBusiness() {
  window.localStorage.removeItem("aiops_business");
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  const csrf = readCookie("aiops_csrf");
  if (csrf) headers.set("X-CSRF-Token", csrf);
  const business = selectedBusiness();
  if (business) headers.set("X-Business-Id", business);
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_MS);
  if (options.signal) {
    options.signal.addEventListener("abort", () => controller.abort(), { once: true });
  }
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      ...options,
      headers,
      credentials: "include",
      signal: controller.signal,
    });
  } catch (err) {
    if (err instanceof Error && err.name === "AbortError") {
      throw new Error("The server did not answer. Open this site from the laptop Wi-Fi address, not localhost.");
    }
    throw err;
  } finally {
    clearTimeout(timer);
  }
  const text = await response.text();
  let data: { detail?: string } | null = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      throw new Error("The request failed.");
    }
  }
  if (!response.ok) {
    throw new Error(data?.detail || "The request failed.");
  }
  return data as T;
}
