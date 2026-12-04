import type { NextConfig } from "next";

const isStaticExport = process.env.NEXT_STATIC_EXPORT === "true";

const nextConfig: NextConfig = {
  output: isStaticExport ? "export" : undefined,
  transpilePackages: ["@pursue/contracts"],
  poweredByHeader: false,
};

export default nextConfig;
