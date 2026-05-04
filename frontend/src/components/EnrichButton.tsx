'use client';

import { useState } from 'react';
import { handleEnrichmentRequest } from '@/lib/handleEnrichmentRequest';
import { useTableStore } from '@/stores/tableStore';

// Inline expandable input. Clicking "Enrich All" expands a text field +
// "Run" button below the toolbar. ESC or X collapses. No modal overlay.
//
// Both this button and the chat-panel input drive the same
// `handleEnrichmentRequest` helper — one conversation, two entry points.
export function EnrichButton() {
  const uploadId = useTableStore((s) => s.uploadId);
  const isEnriching = useTableStore((s) => s.isEnriching);

  const [isOpen, setIsOpen] = useState(false);
  const [message, setMessage] = useState('Find the CTO and their email');

  if (!uploadId) return null;

  const onRun = async () => {
    if (!message.trim()) return;
    setIsOpen(false);
    await handleEnrichmentRequest(message.trim());
  };

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-3">
        <button
          type="button"
          disabled={isEnriching}
          onClick={() => setIsOpen((v) => !v)}
          className="rounded border border-transparent bg-accent px-4 py-2 text-xs font-semibold uppercase tracking-label text-white transition hover:bg-accent-hover disabled:opacity-50"
        >
          {isEnriching ? 'Enriching…' : isOpen ? 'Cancel' : 'Enrich All'}
        </button>
        {isEnriching && (
          <span className="inline-flex items-center gap-2 text-xs text-secondary">
            <span className="inline-block h-3 w-3 rounded-full border border-secondary border-t-accent spin" />
            Running enrichment, this may take a few minutes…
          </span>
        )}
      </div>
      {isOpen && !isEnriching && (
        <div className="flex items-center gap-2 rounded border border-border-subtle bg-surface p-2">
          <input
            type="text"
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape') setIsOpen(false);
              if (e.key === 'Enter') void onRun();
            }}
            autoFocus
            placeholder="What do you want to find?"
            className="flex-1 bg-transparent px-2 py-1.5 text-base text-primary placeholder:text-muted focus:outline-none"
          />
          <button
            type="button"
            onClick={() => void onRun()}
            disabled={!message.trim()}
            className="rounded border border-transparent bg-accent px-3 py-1.5 text-xs font-semibold uppercase tracking-label text-white transition hover:bg-accent-hover disabled:opacity-50"
          >
            Run
          </button>
          <button
            type="button"
            onClick={() => setIsOpen(false)}
            aria-label="Close"
            className="rounded border border-border-subtle bg-elevated px-2 py-1.5 text-xs text-secondary transition hover:text-primary"
          >
            ✕
          </button>
        </div>
      )}
    </div>
  );
}
