import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  output: "standalone",
  webpack(config) {
    config.module = config.module || {};
    config.module.parser = config.module.parser || {};
    config.module.parser.javascript = {
      ...(config.module.parser.javascript || {}),
      // @astryxdesign/core feature-detects React 19.2+ `React.Activity` at runtime
      exportsPresence: "warn",
    };
    return config;
  },
};

export default nextConfig;
