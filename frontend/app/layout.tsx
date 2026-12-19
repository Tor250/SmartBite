import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "SmartBite — идеи для вашей кухни",
  description: "Рецепты с учётом продуктов, пожеланий и доступной техники",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="ru">
      <head><link rel="preload" href="/fonts/pt-serif-regular-v19.ttf" as="font" type="font/ttf" crossOrigin="anonymous" /></head>
      <body>{children}</body>
    </html>
  );
}
