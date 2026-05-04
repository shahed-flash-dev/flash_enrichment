'use client';

import { ChatPanel } from '@/components/ChatPanel';
import { DataTable } from '@/components/DataTable';
import { EnrichButton } from '@/components/EnrichButton';
import { FileUpload } from '@/components/FileUpload';
import { StatusBar } from '@/components/StatusBar';
import { TopNav } from '@/components/TopNav';
import { useTableStore } from '@/stores/tableStore';

export default function DashboardPage() {
  const uploadId = useTableStore((s) => s.uploadId);
  const enrichmentResults = useTableStore((s) => s.enrichmentResults);
  const errorMessage = useTableStore((s) => s.errorMessage);

  return (
    <div className="flex h-screen flex-col bg-base">
      <TopNav />

      <div className="flex flex-1 overflow-hidden">
        <main className="flex flex-1 flex-col overflow-hidden">
          {!uploadId ? (
            <FileUpload />
          ) : (
            <>
              <Toolbar />
              <div className="flex-1 overflow-hidden">
                <DataTable />
              </div>
              {enrichmentResults?.clarification && (
                <div className="border-t border-border bg-card px-5 py-3 text-xs text-info">
                  <span className="mr-2 uppercase tracking-label text-2xs text-muted">
                    Clarification
                  </span>
                  {enrichmentResults.clarification}
                </div>
              )}
              {errorMessage && (
                <div className="border-t border-error bg-card px-5 py-3 text-xs text-error">
                  {errorMessage}
                </div>
              )}
            </>
          )}
        </main>

        <ChatPanel />
      </div>

      <StatusBar />
    </div>
  );
}

function Toolbar() {
  const rows = useTableStore((s) => s.rows);
  const enrichmentResults = useTableStore((s) => s.enrichmentResults);

  return (
    <div className="flex items-start justify-between gap-4 border-b border-border bg-surface px-5 py-3">
      <div className="flex flex-col gap-1">
        <span className="text-2xs uppercase tracking-label text-muted">
          Leads
        </span>
        <span className="text-md font-semibold text-primary">
          {rows.length} row{rows.length === 1 ? '' : 's'}
          {enrichmentResults && (
            <span className="ml-3 text-xs font-normal text-secondary">
              · {enrichmentResults.successful} enriched ·{' '}
              {enrichmentResults.failed} failed
            </span>
          )}
        </span>
      </div>
      <EnrichButton />
    </div>
  );
}
