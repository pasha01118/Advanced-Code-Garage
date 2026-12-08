import type { Metadata } from "next";
import "./globals.css";
import { BannerWrapper } from "@/components/BannerWrapper";
import { PreferencesInitializer } from "@/components/preferences-initializer";
import { Analytics } from "@vercel/analytics/next";

export const metadata: Metadata = {
  title: "Advanced Code Garage | Agent Hub",
  description: "Autonomous Multi-Agent Developer Ecosystem",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="dark">
      <body className="bg-slate-950 text-slate-100 antialiased">
        <PreferencesInitializer />
        <BannerWrapper>{children}</BannerWrapper>
        <Analytics />
      </body>
    </html>
  );
}
