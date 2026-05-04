// Hand-mirrored from backend Pydantic schemas. Codegen comes in a
// later sprint; for MVP this stays small enough to maintain by eye.

export interface ColumnMapping {
  company_name: string | null;
  domain: string | null;
  contact_name: string | null;
  email: string | null;
}

export interface UploadResponse {
  upload_id: string;
  row_count: number;
  columns: string[];
  preview: Record<string, unknown>[];
  column_mapping: ColumnMapping;
}

export interface StartEnrichmentRequest {
  upload_id: string;
  message: string;
  column_mapping?: ColumnMapping | null;
}

export type AgentStatus = 'success' | 'partial' | 'failed';

export interface AgentResult {
  task_id: string;
  agent: string;
  status: AgentStatus;
  data: Record<string, unknown> | null;
  confidence: number | null;
  confidence_reason: string | null;
  tokens_used: number | null;
  method_log: string[] | null;
  error_message: string | null;
}

export interface LeadEnrichmentResult {
  lead_index: number;
  lead_domain: string;
  results: Record<string, AgentResult>;
}

export type JobStatus = 'completed' | 'partial' | 'failed';

export interface EnrichmentJobResult {
  status: JobStatus;
  plan_summary: string | null;
  clarification: string | null;
  leads: LeadEnrichmentResult[];
  total_leads: number;
  successful: number;
  failed: number;
}

export interface StartEnrichmentResponse {
  upload_id: string;
  result: EnrichmentJobResult;
}

export interface ChatRequest {
  message: string;
  upload_id?: string | null;
}

export interface ChatResponse {
  upload_id: string | null;
  result: EnrichmentJobResult;
}
