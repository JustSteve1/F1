import type { Metadata, Viewport } from "next";

export const metadata: Metadata = {
  title: "Live timing",
  description: "Follow the current Formula 1 session on your phone.",
  appleWebApp: {
    capable: true,
    title: "Live timing",
    statusBarStyle: "black-translucent",
  },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  maximumScale: 1,
  viewportFit: "cover",
  themeColor: "#000000",
};

export default function FollowLayout({ children }: { children: React.ReactNode }) {
  return children;
}
