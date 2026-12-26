import type { Metadata } from "next";
import { Inter, JetBrains_Mono, Noto_Sans_Devanagari } from "next/font/google";
import "./globals.css";
import { AuthProvider } from "@/components/auth";
import { Nav } from "@/components/nav";

const inter = Inter({ variable: "--font-inter", subsets: ["latin"] });
const mono = JetBrains_Mono({ variable: "--font-mono", subsets: ["latin"] });
const deva = Noto_Sans_Devanagari({ variable: "--font-deva", subsets: ["devanagari"], weight: ["400", "500"] });

export const metadata: Metadata = {
  title: "Haggle: talk to an AI that negotiates prices",
  description:
    "Play the vendor and bargain with an AI purchasing agent in English or Hinglish. A policy engine owns every number, so it never crosses the budget.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${inter.variable} ${mono.variable} ${deva.variable}`}>
      <body>
        <AuthProvider>
          <div className="banner">
            <span>Phone calls are paused: no Twilio balance or number yet.</span>
            <span className="sep">Your browser mic plays the vendor&apos;s phone line, through the same pipeline.</span>
          </div>
          <Nav />
          {children}
        </AuthProvider>
      </body>
    </html>
  );
}
