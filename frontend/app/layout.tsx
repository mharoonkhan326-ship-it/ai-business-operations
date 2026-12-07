import "./globals.css";
import type { ReactNode } from "react";
import Script from "next/script";
import Chrome from "../components/Chrome";
import ScreenBar from "../components/ScreenBar";

export const metadata = {
  title: "AI Business Operations Manager",
  description: "Multi-tenant operations dashboard for customer enquiries and orders.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <Script id="strip-cursor-ref" strategy="beforeInteractive">{`
          (function () {
            function strip() {
              var nodes = document.querySelectorAll("[data-cursor-ref]");
              for (var i = 0; i < nodes.length; i++) nodes[i].removeAttribute("data-cursor-ref");
              return nodes.length;
            }
            var observer = new MutationObserver(function () { strip(); });
            observer.observe(document.documentElement, { subtree: true, childList: true, attributes: true, attributeFilter: ["data-cursor-ref"] });
            strip();
            window.__stopCursorRefStrip = function () { strip(); observer.disconnect(); };
          })();
        `}</Script>
        <ScreenBar />
        <Chrome>{children}</Chrome>
      </body>
    </html>
  );
}
