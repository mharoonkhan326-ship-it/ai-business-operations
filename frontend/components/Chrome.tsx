"use client";

import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import AppShell from "./AppShell";

export default function Chrome({ children }: { children: ReactNode }) {
  const path = usePathname();
  if (path.startsWith("/app")) {
    return <AppShell>{children}</AppShell>;
  }
  return children;
}
