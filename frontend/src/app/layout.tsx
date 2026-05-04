import type { Metadata } from 'next';
import './globals.css';

export const metadata: Metadata = {
  title: 'Flash Enrichment',
  description: 'Multi-agent B2B data enrichment platform.',
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className="dark">
      <body className="bg-base text-primary">{children}</body>
    </html>
  );
}
