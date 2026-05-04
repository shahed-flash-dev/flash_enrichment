'use client';

// Three pulsing dots inside an AI-style bubble. Pure CSS animation —
// keyframes are inlined in this file's <style> tag so the component is
// self-contained.
export function ThinkingIndicator() {
  return (
    <div className="flex items-center gap-1.5 rounded-lg rounded-bl-sm border border-border-subtle bg-card px-3 py-2.5">
      <Dot delay="0s" />
      <Dot delay="0.15s" />
      <Dot delay="0.3s" />
      <style>{`
        @keyframes thinking-pulse {
          0%, 80%, 100% { transform: scale(1); opacity: 0.5; }
          40% { transform: scale(1.4); opacity: 1; }
        }
      `}</style>
    </div>
  );
}

function Dot({ delay }: { delay: string }) {
  return (
    <span
      className="inline-block h-1.5 w-1.5 rounded-full bg-muted"
      style={{
        animation: 'thinking-pulse 1.2s ease-in-out infinite',
        animationDelay: delay,
      }}
    />
  );
}
