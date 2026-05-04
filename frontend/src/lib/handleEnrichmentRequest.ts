import { sendChat, startEnrichment } from '@/lib/api';
import { useChatStore } from '@/stores/chatStore';
import { useTableStore } from '@/stores/tableStore';

// Single coordination function called from BOTH the toolbar's
// EnrichButton and the chat panel's input. Owns the cross-store
// orchestration that neither chatStore nor tableStore should know about.
//
// Branches on whether an upload exists:
// - Yes → /enrichment/start (synchronous, returns the full bundle)
// - No  → /chat (Manager-only, returns a plan/clarification with no leads)
//
// Updates:
// - chatStore: user message → loading → assistant + (optional) progress
// - tableStore: setEnrichmentResults so the Contact/Email columns light up
export async function handleEnrichmentRequest(message: string): Promise<void> {
  const trimmed = message.trim();
  if (!trimmed) return;

  const chat = useChatStore.getState();
  const table = useTableStore.getState();

  chat.addMessage({ role: 'user', content: trimmed });
  chat.setLoading(true);
  table.setIsEnriching(true);
  table.setErrorMessage(null);

  try {
    const result = table.uploadId
      ? (await startEnrichment(table.uploadId, trimmed)).result
      : (await sendChat(trimmed)).result;

    // Manager wanted clarification — surface it as an assistant message
    // and stop here. No table update; no progress bubble.
    if (result.clarification) {
      chat.addMessage({
        role: 'assistant',
        content: result.clarification,
      });
      return;
    }

    const summary =
      result.plan_summary ||
      `Enrichment ${result.status} · ${result.successful}/${result.total_leads} leads succeeded.`;

    chat.addMessage({ role: 'assistant', content: summary });

    if (result.leads.length > 0) {
      chat.addMessage({
        role: 'progress',
        content: `${result.successful}/${result.total_leads} enriched`,
        leadResults: result.leads,
      });
      table.setEnrichmentResults(result);
    }
  } catch (err) {
    const messageText =
      err instanceof Error ? err.message : 'Something went wrong.';
    chat.addMessage({ role: 'error', content: messageText });
    table.setErrorMessage(messageText);
  } finally {
    chat.setLoading(false);
    table.setIsEnriching(false);
  }
}
