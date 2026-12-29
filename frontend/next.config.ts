import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  devIndicators: false,
  // Единственная страница с динамическими метаданными — публичный рецепт.
  // Все клиенты, включая роботов без известного User-Agent, должны получить их в head.
  htmlLimitedBots: /.*/,
  output: "standalone",
};

export default nextConfig;
