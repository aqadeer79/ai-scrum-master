import type { NextConfig } from "next";

// Read when the app is built, so the Docker image sets it as a build argument.
const API_URL = process.env.API_URL ?? "http://127.0.0.1:8000";

const config: NextConfig = {
  output: "standalone",
  // The development badge covers the name of the person signed in.
  devIndicators: false,
  // The browser only talks to this app, so the API needs no cross-origin access.
  rewrites: async () => [{ source: "/api/:path*", destination: `${API_URL}/api/:path*` }],
  // A local model may need a while for its first answer.
  experimental: { proxyTimeout: 300_000 },
};

export default config;
