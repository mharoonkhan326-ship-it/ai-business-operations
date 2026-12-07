"use client";

import Link from "next/link";

export default function BackBar({ href, parent, current }: { href: string; parent: string; current: string }) {
  return (
    <p className="tiny muted">
      <Link className="button-secondary" href={href}>Back</Link>{" "}
      <Link href={href}>{parent}</Link>
      <span> / {current}</span>
    </p>
  );
}
