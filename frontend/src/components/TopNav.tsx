'use client';

// 48px-tall app bar. Pure layout — no state, no interactions for MVP
// beyond the static credits/avatar. Real auth lands later.
export function TopNav() {
  const credits = 1250;
  const userInitial = 'M';

  return (
    <header className="flex h-12 items-center justify-between border-b border-border bg-surface px-5">
      <div className="flex items-center gap-4">
        <div className="flex items-baseline">
          <span className="font-extrabold text-lg tracking-tight">Flash</span>
          <span className="font-extrabold text-lg text-accent">.</span>
        </div>
        <div className="h-5 w-px bg-border" />
        <span className="text-2xs uppercase tracking-label text-muted">
          Dashboard
        </span>
      </div>

      <div className="flex items-center gap-3">
        <div className="flex items-center gap-1.5 rounded border border-border-subtle bg-elevated px-2.5 py-1 text-xs">
          <span className="text-secondary">Credits</span>
          <span className="font-mono text-primary">{credits.toLocaleString()}</span>
        </div>
        <div className="flex h-7 w-7 items-center justify-center rounded-full border border-border-subtle bg-card text-xs font-semibold text-primary">
          {userInitial}
        </div>
      </div>
    </header>
  );
}
