import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "SupportBridge",
  description:
    "Evidence-first, four-agent checkout regression investigations with independent verification and human review. Synthetic demo environment.",
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
