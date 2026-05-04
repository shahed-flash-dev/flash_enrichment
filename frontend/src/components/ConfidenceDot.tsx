'use client';

interface ConfidenceDotProps {
  confidence: number | null;
  status?: 'pending' | 'processing' | 'success' | 'partial' | 'failed' | null;
}

// Visual hierarchy: status overrides confidence (a 'processing' row should
// show a spinner even if a stale confidence value exists). Then confidence
// buckets drive the colour. Null + no status → dash placeholder.
export function ConfidenceDot({ confidence, status }: ConfidenceDotProps) {
  if (status === 'processing') {
    return (
      <span
        className="inline-block h-3 w-3 rounded-full border border-secondary border-t-accent spin"
        title="Enriching…"
        aria-label="Enriching"
      />
    );
  }

  if (status === 'failed') {
    return (
      <span
        className="inline-flex items-center gap-1.5 text-2xs uppercase tracking-label text-error"
        title="Enrichment failed for this row"
      >
        <span className="inline-block h-2 w-2 rounded-full bg-error" />
        Not found
      </span>
    );
  }

  if (confidence === null || confidence === undefined) {
    return (
      <span className="text-muted" title="Not yet enriched">
        —
      </span>
    );
  }

  const bucket =
    confidence >= 80 ? 'success' : confidence >= 50 ? 'warning' : 'error';
  const colourClass = {
    success: 'bg-success',
    warning: 'bg-warning',
    error: 'bg-error',
  }[bucket];

  return (
    <span
      className={`inline-block h-2 w-2 rounded-full ${colourClass}`}
      title={`${confidence}% confidence`}
      aria-label={`${confidence}% confidence`}
    />
  );
}
