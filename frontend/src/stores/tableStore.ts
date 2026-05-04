import { create } from 'zustand';
import type {
  EnrichmentJobResult,
  LeadEnrichmentResult,
  UploadResponse,
} from '@/lib/types';

interface EnrichmentProgress {
  completed: number;
  total: number;
}

interface TableState {
  uploadId: string | null;
  columns: string[];
  rows: Record<string, unknown>[];
  enrichmentResults: EnrichmentJobResult | null;
  isUploading: boolean;
  isEnriching: boolean;
  enrichmentProgress: EnrichmentProgress | null;
  errorMessage: string | null;

  setUpload: (data: UploadResponse) => void;
  setIsUploading: (value: boolean) => void;
  setEnrichmentResults: (results: EnrichmentJobResult) => void;
  setIsEnriching: (value: boolean) => void;
  setEnrichmentProgress: (progress: EnrichmentProgress | null) => void;
  setErrorMessage: (message: string | null) => void;
  reset: () => void;
}

export const useTableStore = create<TableState>((set) => ({
  uploadId: null,
  columns: [],
  rows: [],
  enrichmentResults: null,
  isUploading: false,
  isEnriching: false,
  enrichmentProgress: null,
  errorMessage: null,

  setUpload: (data) =>
    set({
      uploadId: data.upload_id,
      columns: data.columns,
      rows: data.preview, // preview is the first 5 rows; full set arrives via results.
      enrichmentResults: null,
      errorMessage: null,
    }),
  setIsUploading: (value) => set({ isUploading: value }),
  setEnrichmentResults: (results) => set({ enrichmentResults: results }),
  setIsEnriching: (value) => set({ isEnriching: value }),
  setEnrichmentProgress: (progress) => set({ enrichmentProgress: progress }),
  setErrorMessage: (message) => set({ errorMessage: message }),

  reset: () =>
    set({
      uploadId: null,
      columns: [],
      rows: [],
      enrichmentResults: null,
      isUploading: false,
      isEnriching: false,
      enrichmentProgress: null,
      errorMessage: null,
    }),
}));

// Selector helper used by the table — O(1) lookup of enrichment results
// by lead row index.
export function leadResultsByIndex(
  results: EnrichmentJobResult | null,
): Map<number, LeadEnrichmentResult> {
  const map = new Map<number, LeadEnrichmentResult>();
  if (!results) return map;
  for (const lead of results.leads) {
    map.set(lead.lead_index, lead);
  }
  return map;
}
