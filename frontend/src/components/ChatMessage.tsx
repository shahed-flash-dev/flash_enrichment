'use client';

import type { ChatMessage as ChatMessageType } from '@/stores/chatStore';
import type { LeadEnrichmentResult } from '@/lib/types';

const TIME_FORMATTER = new Intl.DateTimeFormat(undefined, {
  hour: 'numeric',
  minute: '2-digit',
  hour12: true,
});

export function ChatMessage({ message }: { message: ChatMessageType }) {
  const time = TIME_FORMATTER.format(message.timestamp);

  if (message.role === 'user') {
    return (
      <div className="flex flex-col items-end gap-1">
        <div className="max-w-[260px] rounded-lg rounded-br-sm bg-accent px-3 py-2 text-base text-white">
          {message.content}
        </div>
        <span className="text-2xs text-muted">{time}</span>
      </div>
    );
  }

  if (message.role === 'error') {
    return (
      <div className="flex flex-col items-start gap-1">
        <div className="max-w-[260px] rounded-lg rounded-bl-sm border border-error bg-card px-3 py-2 text-base text-error">
          {message.content}
        </div>
        <span className="text-2xs text-muted">{time}</span>
      </div>
    );
  }

  if (message.role === 'progress' && message.leadResults) {
    return (
      <div className="flex flex-col items-start gap-1">
        <div className="w-full max-w-[260px] rounded-lg rounded-bl-sm border border-border-subtle bg-card px-3 py-2.5">
          <div className="text-xs text-secondary">{message.content}</div>
          <ul className="mt-2 flex flex-col gap-1">
            {message.leadResults.map((lead) => (
              <ProgressRow key={lead.lead_index} lead={lead} />
            ))}
          </ul>
        </div>
        <span className="text-2xs text-muted">{time}</span>
      </div>
    );
  }

  // assistant
  return (
    <div className="flex flex-col items-start gap-1">
      <div className="max-w-[260px] rounded-lg rounded-bl-sm border border-border-subtle bg-card px-3 py-2 text-base text-primary">
        {message.content}
      </div>
      <span className="text-2xs text-muted">{time}</span>
    </div>
  );
}

function ProgressRow({ lead }: { lead: LeadEnrichmentResult }) {
  const agents = Object.values(lead.results);
  const total = agents.length;
  const succeeded = agents.filter((a) => a.status === 'success').length;

  let icon: string;
  let colour: string;
  if (total === 0 || succeeded === 0) {
    icon = '✕';
    colour = 'text-error';
  } else if (succeeded === total) {
    icon = '✓';
    colour = 'text-success';
  } else {
    icon = '~';
    colour = 'text-warning';
  }

  return (
    <li className="flex items-center justify-between gap-3 text-xs">
      <span className="flex items-center gap-2 truncate">
        <span className={`font-mono ${colour}`}>{icon}</span>
        <span className="truncate text-primary">{lead.lead_domain || `Lead #${lead.lead_index + 1}`}</span>
      </span>
      <span className="font-mono text-2xs text-muted">
        {succeeded}/{total}
      </span>
    </li>
  );
}
