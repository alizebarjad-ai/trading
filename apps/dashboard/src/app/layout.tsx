import type { Metadata } from "next";
import type { ReactNode } from "react";

export const metadata: Metadata = {
  title: "AAT Command Center",
  description: "Live status from the public API",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body
        style={{
          margin: 0,
          fontFamily: "system-ui, sans-serif",
          background: "#0f1115",
          color: "#e6e8ec",
        }}
      >
        {children}
      </body>
    </html>
  );
}
