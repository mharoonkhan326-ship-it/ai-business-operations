import type { NextConfig } from "next";

// Set at image build time on Render. Empty locally, where Caddy serves /api on the same origin.
const apiProxy = process.env.API_PROXY_URL?.replace(/\/$/, "") ?? "";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  async rewrites() {
    if (!apiProxy) return [];
    return [{ source: "/api/:path*", destination: `${apiProxy}/api/:path*` }];
  },
  async headers() {
    return [
      {
        source: "/((?!_next/static).*)",
        headers: [{ key: "Cache-Control", value: "no-store, must-revalidate" }],
      },
    ];
  },
};

export default nextConfig;
