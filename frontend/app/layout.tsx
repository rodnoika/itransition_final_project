import type { Metadata } from "next";
import { Public_Sans } from "next/font/google";
import { Nav } from "@/components/nav";
import "./globals.css";

const publicSans = Public_Sans({
  variable: "--font-public-sans",
  subsets: ["latin"],
  weight: ["400", "500", "600", "700", "800"],
});

export const metadata: Metadata = {
  title: { default: "NYC mobility, air and money", template: "%s · NYC mobility, air and money" },
  description: "How taxi demand, air quality and exchange rates move together in New York City.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${publicSans.variable} antialiased`}>
      <body className="min-h-dvh">
        <div className="mx-auto flex min-h-dvh max-w-[1440px] flex-col md:flex-row">
          <Nav />
          <main className="min-w-0 flex-1 px-4 pb-16 pt-6 sm:px-8 md:pt-10">{children}</main>
        </div>
      </body>
    </html>
  );
}
