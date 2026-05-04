import { create } from 'zustand';
import type { LeadEnrichmentResult } from '@/lib/types';

export type ChatRole = 'user' | 'assistant' | 'progress' | 'error';

export interface ChatMessage {
  id: string;
  role: ChatRole;
  content: string;
  timestamp: Date;
  // Populated only for `progress` messages so the bubble can render
  // per-lead status icons rather than re-deriving them from the table store.
  leadResults?: LeadEnrichmentResult[];
}

interface ChatState {
  messages: ChatMessage[];
  isLoading: boolean;
  addMessage: (message: Omit<ChatMessage, 'id' | 'timestamp'>) => void;
  setLoading: (value: boolean) => void;
  clearMessages: () => void;
}

export const useChatStore = create<ChatState>((set) => ({
  messages: [],
  isLoading: false,
  addMessage: (message) =>
    set((state) => ({
      messages: [
        ...state.messages,
        {
          ...message,
          id: crypto.randomUUID(),
          timestamp: new Date(),
        },
      ],
    })),
  setLoading: (value) => set({ isLoading: value }),
  clearMessages: () => set({ messages: [] }),
}));
