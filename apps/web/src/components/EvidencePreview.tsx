"use client";

import { useId, useRef } from "react";
import {
  ArrowsLeftRight,
  PaperPlaneTilt,
  SpinnerGap,
  Trash,
  WarningCircle,
} from "@phosphor-icons/react";
import { formatByteSize, validateEvidenceFile } from "@/lib/evidence-validation";

interface EvidencePreviewProps {
  file: File;
  previewUrl: string;
  isSubmitting: boolean;
  isUnreadable: boolean;
  onImageDecodeOk: () => void;
  onImageDecodeError: () => void;
  onReplaceFile: (file: File) => void;
  onValidationError: (message: string) => void;
  onRemove: () => void;
  onSubmit: () => void;
}

export function EvidencePreview({
  file,
  previewUrl,
  isSubmitting,
  isUnreadable,
  onImageDecodeOk,
  onImageDecodeError,
  onReplaceFile,
  onValidationError,
  onRemove,
  onSubmit,
}: EvidencePreviewProps) {
  const replaceInputId = useId();
  const replaceInputRef = useRef<HTMLInputElement | null>(null);

  return (
    <div className="space-y-4">
      <div className="overflow-hidden rounded-lg border border-slate-200 bg-slate-100">
        {isUnreadable ? (
          <div className="flex min-h-[240px] flex-col items-center justify-center gap-2 p-6 text-center">
            <WarningCircle
              size={28}
              weight="bold"
              aria-hidden="true"
              className="text-rose-700"
            />
            <p className="text-sm font-medium text-slate-900">
              Unable to preview the selected photograph
            </p>
            <p className="max-w-md text-xs text-slate-600">
              The file could not be decoded as a valid image. Choose another JPEG,
              PNG, or WebP photograph before submitting.
            </p>
          </div>
        ) : (
          <div className="flex items-center justify-center bg-slate-900/5 p-3">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={previewUrl}
              alt={`Selected counter evidence preview: ${file.name}`}
              onLoad={onImageDecodeOk}
              onError={onImageDecodeError}
              className="max-h-[420px] w-full rounded object-contain"
            />
          </div>
        )}
      </div>

      <div className="flex flex-col gap-3 rounded-md border border-slate-200 bg-slate-50 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0 space-y-0.5">
          <p className="truncate text-sm font-medium text-slate-900" title={file.name}>
            {file.name}
          </p>
          <p className="font-mono text-xs text-slate-600 tabular-nums">
            {formatByteSize(file.size)}
            {file.type ? ` · ${file.type}` : ""}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <input
            ref={replaceInputRef}
            id={replaceInputId}
            type="file"
            accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp"
            disabled={isSubmitting}
            className="sr-only"
            onChange={(event) => {
              const nextFile = event.target.files?.[0];
              event.target.value = "";
              if (!nextFile || isSubmitting) {
                return;
              }
              const validation = validateEvidenceFile(nextFile);
              if (!validation.valid) {
                onValidationError(validation.error);
                return;
              }
              onReplaceFile(nextFile);
            }}
          />

          <button
            type="button"
            disabled={isSubmitting}
            onClick={() => replaceInputRef.current?.click()}
            className="inline-flex min-h-[38px] items-center justify-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:cursor-not-allowed disabled:opacity-60"
          >
            <ArrowsLeftRight size={15} weight="bold" aria-hidden="true" />
            <span>Replace photo</span>
          </button>

          <button
            type="button"
            disabled={isSubmitting}
            onClick={onRemove}
            className="inline-flex min-h-[38px] items-center justify-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-rose-700 transition-colors hover:border-rose-200 hover:bg-rose-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:cursor-not-allowed disabled:opacity-60"
          >
            <Trash size={15} weight="bold" aria-hidden="true" />
            <span>Remove photo</span>
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
        <p className="text-xs text-slate-500">
          Full original framing is preserved without cropping.
        </p>

        <button
          type="button"
          disabled={isSubmitting || isUnreadable}
          onClick={onSubmit}
          className="inline-flex min-h-[42px] items-center justify-center gap-2 rounded-md bg-blue-600 px-5 py-2.5 text-sm font-medium text-white shadow-xs transition-colors hover:bg-blue-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-60"
        >
          {isSubmitting ? (
            <>
              <SpinnerGap
                size={16}
                weight="bold"
                aria-hidden="true"
                className="animate-spin"
              />
              <span>Uploading photograph...</span>
            </>
          ) : (
            <>
              <PaperPlaneTilt size={16} weight="bold" aria-hidden="true" />
              <span>Submit evidence</span>
            </>
          )}
        </button>
      </div>
    </div>
  );
}
