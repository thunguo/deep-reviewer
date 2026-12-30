import "./globals.css";

import type { Metadata } from "next";
import type { ReactNode } from "react";
import { Geist_Mono } from "next/font/google";
import { Providers } from "@/components/Providers";

const geistMono = Geist_Mono({
  subsets: ["latin"],
  variable: "--font-geist-mono",
  display: "swap",
});

export const metadata: Metadata = {
  title: "DeepReviewer — Zero-Webhook Self-Hosted AI Code Review Workbench",
  description:
    "Self-hosted AI Code Review Workbench built on LangChain DeepAgents with Zero-Trust No-Merge enforcement, adaptive sandboxes, and authentic per-user GitHub/GitLab identity.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="zh-CN" data-theme="dark" className={geistMono.variable} suppressHydrationWarning>
      <body className="min-h-screen antialiased">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
