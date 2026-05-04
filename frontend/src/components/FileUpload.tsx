'use client';

import { useCallback, useRef, useState } from 'react';
import { uploadFile } from '@/lib/api';
import { useTableStore } from '@/stores/tableStore';

const MAX_BYTES = 10 * 1024 * 1024;
const ALLOWED = ['.csv', '.xlsx', '.xls'];

function hasValidExtension(name: string): boolean {
  const lower = name.toLowerCase();
  return ALLOWED.some((ext) => lower.endsWith(ext));
}

export function FileUpload() {
  const setUpload = useTableStore((s) => s.setUpload);
  const setIsUploading = useTableStore((s) => s.setIsUploading);
  const isUploading = useTableStore((s) => s.isUploading);
  const setErrorMessage = useTableStore((s) => s.setErrorMessage);
  const errorMessage = useTableStore((s) => s.errorMessage);

  const [isDragging, setIsDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const handleFile = useCallback(
    async (file: File) => {
      setErrorMessage(null);
      if (!hasValidExtension(file.name)) {
        setErrorMessage(
          `Unsupported file type. Allowed: ${ALLOWED.join(', ')}`,
        );
        return;
      }
      if (file.size > MAX_BYTES) {
        setErrorMessage(
          `File too large (${(file.size / 1024 / 1024).toFixed(1)} MB). Max 10 MB.`,
        );
        return;
      }
      setIsUploading(true);
      try {
        const response = await uploadFile(file);
        setUpload(response);
      } catch (err) {
        setErrorMessage(
          err instanceof Error ? err.message : 'Upload failed.',
        );
      } finally {
        setIsUploading(false);
      }
    },
    [setUpload, setIsUploading, setErrorMessage],
  );

  const onDrop = useCallback(
    (e: React.DragEvent<HTMLDivElement>) => {
      e.preventDefault();
      setIsDragging(false);
      const file = e.dataTransfer.files?.[0];
      if (file) {
        void handleFile(file);
      }
    },
    [handleFile],
  );

  const onChange = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      const file = e.target.files?.[0];
      if (file) {
        void handleFile(file);
      }
      e.target.value = ''; // allow re-uploading the same file
    },
    [handleFile],
  );

  return (
    <div className="flex h-full w-full items-center justify-center p-8">
      <div className="w-full max-w-2xl">
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setIsDragging(true);
          }}
          onDragLeave={() => setIsDragging(false)}
          onDrop={onDrop}
          className={`flex flex-col items-center justify-center gap-4 rounded-lg border border-dashed bg-surface p-12 transition ${
            isDragging
              ? 'border-accent bg-elevated'
              : 'border-border-subtle'
          }`}
        >
          <div className="flex h-12 w-12 items-center justify-center rounded border border-border-subtle bg-elevated">
            <svg
              width="20"
              height="20"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.5"
              className="text-secondary"
            >
              <path d="M12 4v12M6 10l6-6 6 6" strokeLinecap="round" strokeLinejoin="round" />
              <path d="M4 20h16" strokeLinecap="round" />
            </svg>
          </div>
          <div className="text-center">
            <p className="text-base text-primary">
              Drop a CSV or Excel file here
            </p>
            <p className="mt-1 text-xs text-secondary">
              Max 10 MB · .csv, .xlsx, .xls
            </p>
          </div>
          <button
            type="button"
            disabled={isUploading}
            onClick={() => inputRef.current?.click()}
            className="rounded border border-border-subtle bg-elevated px-4 py-2 text-xs font-medium uppercase tracking-label text-primary transition hover:border-accent hover:bg-card disabled:opacity-50"
          >
            {isUploading ? 'Uploading…' : 'Browse'}
          </button>
          <input
            ref={inputRef}
            type="file"
            accept=".csv,.xlsx,.xls"
            onChange={onChange}
            className="hidden"
          />
        </div>
        {errorMessage && (
          <div className="mt-4 rounded border border-error bg-card px-4 py-3 text-xs text-error">
            {errorMessage}
          </div>
        )}
      </div>
    </div>
  );
}
