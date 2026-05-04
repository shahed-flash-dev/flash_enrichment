'use client';

import { useEffect, useRef, useState } from 'react';
import { ChatMessage } from '@/components/ChatMessage';
import { ThinkingIndicator } from '@/components/ThinkingIndicator';
import { handleEnrichmentRequest } from '@/lib/handleEnrichmentRequest';
import { useChatStore } from '@/stores/chatStore';
import { useTableStore } from '@/stores/tableStore';

// 320px right sidebar. Header / scrollable messages / input. The chat
// is visible from the very first paint — pre-upload messages route to
// /chat (Manager-only) so the user can ask questions before they
// upload anything.
export function ChatPanel() {
  const messages = useChatStore((s) => s.messages);
  const isLoading = useChatStore((s) => s.isLoading);
  const isEnriching = useTableStore((s) => s.isEnriching);

  const [input, setInput] = useState('');
  const inputRef = useRef<HTMLInputElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  // Auto-scroll to the bottom whenever a new message lands or the
  // thinking indicator toggles.
  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages.length, isLoading]);

  const onSend = async () => {
    const text = input.trim();
    if (!text || isLoading || isEnriching) return;
    setInput('');
    inputRef.current?.focus();
    await handleEnrichmentRequest(text);
  };

  const inputDisabled = isLoading || isEnriching;
  const placeholder = inputDisabled ? 'Enriching…' : 'Ask Flash AI…';

  return (
    <aside className="flex h-full w-80 flex-col border-l border-border bg-surface">
      <header className="flex h-12 items-center gap-2 border-b border-border px-4">
        <span className="inline-block h-2 w-2 rounded-full bg-success" />
        <span className="text-sm font-semibold text-primary">Flash AI</span>
      </header>

      <div ref={scrollRef} className="flex flex-1 flex-col gap-2.5 overflow-y-auto p-3">
        {messages.map((message) => (
          <ChatMessage key={message.id} message={message} />
        ))}
        {isLoading && (
          <div className="flex flex-col items-start gap-1">
            <ThinkingIndicator />
          </div>
        )}
      </div>

      <div className="border-t border-border bg-surface p-3">
        <div className="flex items-center gap-2 rounded-md border border-border-subtle bg-elevated px-3 py-1.5">
          <input
            ref={inputRef}
            type="text"
            value={input}
            disabled={inputDisabled}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                void onSend();
              }
            }}
            placeholder={placeholder}
            className="flex-1 bg-transparent py-1 text-base text-primary placeholder:text-muted focus:outline-none disabled:cursor-not-allowed"
          />
          <button
            type="button"
            onClick={() => void onSend()}
            disabled={inputDisabled || !input.trim()}
            aria-label="Send message"
            className="flex h-6 w-6 items-center justify-center rounded-md bg-accent text-white transition hover:bg-accent-hover disabled:opacity-40"
          >
            <svg
              width="12"
              height="12"
              viewBox="0 0 12 12"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M6 10V2" />
              <path d="M2.5 5.5L6 2l3.5 3.5" />
            </svg>
          </button>
        </div>
      </div>
    </aside>
  );
}
