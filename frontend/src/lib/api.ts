import type {
  ChatResponse,
  StartEnrichmentResponse,
  UploadResponse,
} from './types';

// All paths are relative — `next.config.js` rewrites /api/* to the
// backend in dev. For hosted environments, NEXT_PUBLIC_API_URL can
// point at an absolute backend URL.
const BASE = process.env.NEXT_PUBLIC_API_URL ?? '';

async function parseOrThrow<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let detail: string | undefined;
    try {
      const body = (await response.json()) as { detail?: string };
      detail = body.detail;
    } catch {
      // body wasn't JSON; fall through to statusText
    }
    throw new Error(detail || response.statusText || `HTTP ${response.status}`);
  }
  return (await response.json()) as T;
}

export async function uploadFile(file: File): Promise<UploadResponse> {
  const form = new FormData();
  form.append('file', file);
  const response = await fetch(`${BASE}/api/v1/uploads`, {
    method: 'POST',
    body: form,
  });
  return parseOrThrow<UploadResponse>(response);
}

export async function startEnrichment(
  uploadId: string,
  message: string,
): Promise<StartEnrichmentResponse> {
  const response = await fetch(`${BASE}/api/v1/enrichment/start`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ upload_id: uploadId, message }),
  });
  return parseOrThrow<StartEnrichmentResponse>(response);
}

export async function getResults(
  uploadId: string,
): Promise<StartEnrichmentResponse> {
  const response = await fetch(
    `${BASE}/api/v1/enrichment/${uploadId}/results`,
  );
  return parseOrThrow<StartEnrichmentResponse>(response);
}

export async function sendChat(
  message: string,
  uploadId?: string,
): Promise<ChatResponse> {
  const response = await fetch(`${BASE}/api/v1/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message, upload_id: uploadId ?? null }),
  });
  return parseOrThrow<ChatResponse>(response);
}
