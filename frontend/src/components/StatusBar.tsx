'use client';

import { useTableStore } from '@/stores/tableStore';

// Bottom bar — only visible while enrichment is running. Thin accent
// progress bar + a one-line status. Hides when idle so it doesn't
// occupy chrome.
export function StatusBar() {
  const isEnriching = useTableStore((s) => s.isEnriching);
  const progress = useTableStore((s) => s.enrichmentProgress);

  if (!isEnriching) return null;

  const completed = progress?.completed ?? 0;
  const total = progress?.total ?? 0;
  const pct = total > 0 ? Math.min(100, Math.round((completed / total) * 100)) : 0;

  return (
    <div className="border-t border-border bg-surface px-5 py-2">
      <div className="flex items-center justify-between gap-4">
        <span className="text-xs text-secondary">
          {total > 0
            ? `${completed}/${total} enriched`
            : 'Enrichment in progress…'}
        </span>
        <span className="font-mono text-2xs uppercase tracking-label text-muted">
          {total > 0 ? `${pct}%` : '—'}
        </span>
      </div>
      <div className="mt-1.5 h-0.5 w-full overflow-hidden rounded-full bg-elevated">
        <div
          className="h-full bg-accent transition"
          style={{ width: total > 0 ? `${pct}%` : '40%' }}
        />
      </div>
    </div>
  );
}
