import { Suspense } from "react";
import DiscoveryBoard from "./DiscoveryBoard";

export default function DiscoveryPage() {
  return (
    <Suspense fallback={<p className="muted">Loading discovery…</p>}>
      <DiscoveryBoard />
    </Suspense>
  );
}
