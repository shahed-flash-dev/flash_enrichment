'use client';

import {
  ColumnDef,
  flexRender,
  getCoreRowModel,
  useReactTable,
} from '@tanstack/react-table';
import { useMemo, useState } from 'react';
import { ConfidenceDot } from '@/components/ConfidenceDot';
import { leadResultsByIndex, useTableStore } from '@/stores/tableStore';
import type { LeadEnrichmentResult } from '@/lib/types';

type Row = Record<string, unknown> & { __index: number };

// Reads a string field from an agent's nested data dict, returning null
// when the agent didn't run, didn't produce data, or the field is absent.
function agentStringField(
  lead: LeadEnrichmentResult | undefined,
  agent: string,
  field: string,
): string | null {
  const result = lead?.results?.[agent];
  if (!result || !result.data) return null;
  const value = (result.data as Record<string, unknown>)[field];
  return typeof value === 'string' && value.length > 0 ? value : null;
}

function agentConfidence(
  lead: LeadEnrichmentResult | undefined,
  agent: string,
): number | null {
  const result = lead?.results?.[agent];
  return result?.confidence ?? null;
}

export function DataTable() {
  const columns = useTableStore((s) => s.columns);
  const rows = useTableStore((s) => s.rows);
  const enrichmentResults = useTableStore((s) => s.enrichmentResults);
  const isEnriching = useTableStore((s) => s.isEnriching);

  const [selected, setSelected] = useState<Set<number>>(new Set());

  const indexedRows = useMemo<Row[]>(
    () => rows.map((r, i) => ({ ...r, __index: i })),
    [rows],
  );

  const leadMap = useMemo(
    () => leadResultsByIndex(enrichmentResults),
    [enrichmentResults],
  );

  const tableColumns = useMemo<ColumnDef<Row>[]>(() => {
    const selectColumn: ColumnDef<Row> = {
      id: '__select',
      header: () => (
        <input
          type="checkbox"
          aria-label="Select all rows"
          checked={selected.size > 0 && selected.size === indexedRows.length}
          onChange={(e) => {
            if (e.target.checked) {
              setSelected(new Set(indexedRows.map((r) => r.__index)));
            } else {
              setSelected(new Set());
            }
          }}
          className="h-3 w-3 cursor-pointer accent-accent"
        />
      ),
      cell: ({ row }) => (
        <input
          type="checkbox"
          aria-label={`Select row ${row.original.__index + 1}`}
          checked={selected.has(row.original.__index)}
          onChange={(e) => {
            const next = new Set(selected);
            if (e.target.checked) next.add(row.original.__index);
            else next.delete(row.original.__index);
            setSelected(next);
          }}
          className="h-3 w-3 cursor-pointer accent-accent"
        />
      ),
      size: 36,
    };

    // Original upload columns — values rendered as plain text.
    const uploadColumns: ColumnDef<Row>[] = columns.map((name) => ({
      id: `col_${name}`,
      header: () => name,
      accessorFn: (row) => row[name],
      cell: ({ getValue }) => {
        const value = getValue();
        return value === null || value === undefined || value === '' ? (
          <span className="text-muted">—</span>
        ) : (
          <span className="text-primary">{String(value)}</span>
        );
      },
    }));

    // Enrichment-result columns. Stable across sprints — agents that
    // don't exist yet render dashes rather than disappearing.
    const enrichmentColumns: ColumnDef<Row>[] = [
      {
        id: 'enrich_contact',
        header: () => 'Contact',
        cell: ({ row }) => {
          const lead = leadMap.get(row.original.__index);
          const name = agentStringField(lead, 'people_finder', 'name');
          const confidence = agentConfidence(lead, 'people_finder');
          const status = lead?.results?.people_finder?.status;
          return (
            <div className="flex items-center gap-2">
              <ConfidenceDot
                confidence={confidence}
                status={
                  isEnriching && !lead
                    ? 'processing'
                    : status === 'failed'
                      ? 'failed'
                      : status ?? null
                }
              />
              {name ? (
                <span className="text-primary">{name}</span>
              ) : (
                !status && <span className="text-muted">—</span>
              )}
            </div>
          );
        },
      },
      {
        id: 'enrich_email',
        header: () => 'Email',
        cell: ({ row }) => {
          const lead = leadMap.get(row.original.__index);
          const email = agentStringField(lead, 'email_agent', 'email');
          const confidence = agentConfidence(lead, 'email_agent');
          const status = lead?.results?.email_agent?.status;
          return (
            <div className="flex items-center gap-2">
              <ConfidenceDot
                confidence={confidence}
                status={
                  isEnriching && !lead
                    ? 'processing'
                    : status === 'failed'
                      ? 'failed'
                      : status ?? null
                }
              />
              {email ? (
                <span className="font-mono text-xs text-primary">{email}</span>
              ) : (
                !status && <span className="text-muted">—</span>
              )}
            </div>
          );
        },
      },
      {
        id: 'enrich_tech',
        header: () => 'Tech Stack',
        cell: () => <span className="text-muted">—</span>,
      },
    ];

    return [selectColumn, ...uploadColumns, ...enrichmentColumns];
  }, [columns, indexedRows, selected, leadMap, isEnriching]);

  const table = useReactTable({
    data: indexedRows,
    columns: tableColumns,
    getCoreRowModel: getCoreRowModel(),
  });

  return (
    <div className="flex h-full flex-col overflow-hidden">
      <div className="overflow-auto">
        <table className="w-full border-collapse">
          <thead className="sticky top-0 z-10 bg-surface">
            {table.getHeaderGroups().map((group) => (
              <tr key={group.id} className="border-b border-border">
                {group.headers.map((header) => (
                  <th
                    key={header.id}
                    style={{ width: header.getSize() }}
                    className="px-3 py-2.5 text-left text-2xs font-medium uppercase tracking-label text-muted"
                  >
                    {header.isPlaceholder
                      ? null
                      : flexRender(
                          header.column.columnDef.header,
                          header.getContext(),
                        )}
                  </th>
                ))}
              </tr>
            ))}
          </thead>
          <tbody>
            {table.getRowModel().rows.map((row) => (
              <tr
                key={row.id}
                className="border-b border-border transition hover:bg-elevated"
              >
                {row.getVisibleCells().map((cell) => (
                  <td key={cell.id} className="px-3 py-2.5 text-sm align-middle">
                    {flexRender(cell.column.columnDef.cell, cell.getContext())}
                  </td>
                ))}
              </tr>
            ))}
            {indexedRows.length === 0 && (
              <tr>
                <td
                  colSpan={tableColumns.length}
                  className="px-3 py-8 text-center text-xs text-muted"
                >
                  No rows to display.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
