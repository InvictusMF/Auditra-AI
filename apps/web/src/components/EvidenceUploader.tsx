"use client";

import { useId, useRef, useState } from "react";
import { UploadSimple, WarningCircle } from "@phosphor-icons/react";
import { validateEvidenceFile } from "@/lib/evidence-validation";

interface EvidenceUploaderProps {
  disabled: boolean;
  onFileValidated: (file: File) => void;
  validationError: string | null;
  onValidationError: (message: string | null) => void;
}

export function EvidenceUploader({
  disabled,
  onFileValidated,
  validationError,
  onValidationError,
}: EvidenceUploaderProps) {
  const inputId = useId();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [isDragging, setIsDragging] = useState(false);

  const handleCandidateFile = (file: File | undefined) => {
    if (!file || disabled) {
      return;
    }

    const result = validateEvidenceFile(file);
    if (!result.valid) {
      onValidationError(result.error);
      return;
    }

    onValidationError(null);
    onFileValidated(file);
  };

  return (
    <div className="space-y-3">
      <div
        onDragOver={(event) => {
          event.preventDefault();
          if (!disabled) {
            setIsDragging(true);
          }
        }}
        onDragLeave={(event) => {
          event.preventDefault();
          setIsDragging(false);
        }}
        onDrop={(event) => {
          event.preventDefault();
          setIsDragging(false);
          if (disabled) {
            return;
          }
          const droppedFile = event.dataTransfer.files?.[0];
          handleCandidateFile(droppedFile);
        }}
        className={`rounded-lg border-2 border-dashed p-6 text-center transition-colors sm:p-8 ${
          disabled
            ? "cursor-not-allowed border-slate-200 bg-slate-50 opacity-70"
            : isDragging
              ? "border-blue-600 bg-blue-50/70"
              : "border-slate-300 bg-slate-50/60 hover:border-slate-400 hover:bg-slate-50"
        }`}
      >
        <input
          ref={inputRef}
          id={inputId}
          type="file"
          accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp"
          disabled={disabled}
          className="sr-only"
          onChange={(event) => {
            const selected = event.target.files?.[0];
            handleCandidateFile(selected);
            // Reset value so re-selecting the exact same filename after fixing or replacing works.
            event.target.value = "";
          }}
        />

        <div className="mx-auto flex max-w-md flex-col items-center gap-3">
          <span className="flex h-11 w-11 items-center justify-center rounded-full border border-slate-200 bg-white text-blue-600 shadow-xs">
            <UploadSimple size={22} weight="bold" aria-hidden="true" />
          </span>

          <div className="space-y-1">
            <label
              htmlFor={inputId}
              className={`block text-sm font-semibold text-slate-900 ${
                disabled ? "cursor-not-allowed" : "cursor-pointer"
              }`}
            >
              Select a checkout counter photograph
            </label>
            <p className="text-sm text-slate-600">
              Drag and drop an image here, or choose a file from your device.
            </p>
            <p className="text-xs text-slate-500">
              Supported formats: JPEG (.jpg, .jpeg), PNG (.png), WebP (.webp)
            </p>
          </div>

          <button
            type="button"
            disabled={disabled}
            onClick={() => inputRef.current?.click()}
            className="mt-1 inline-flex min-h-[40px] items-center justify-center gap-2 rounded-md border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 shadow-xs transition-colors hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:cursor-not-allowed disabled:opacity-60"
          >
            <UploadSimple size={16} weight="bold" aria-hidden="true" />
            <span>Choose photograph</span>
          </button>
        </div>
      </div>

      {validationError && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-md border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
        >
          <WarningCircle
            size={18}
            weight="bold"
            aria-hidden="true"
            className="mt-0.5 shrink-0 text-rose-700"
          />
          <span>{validationError}</span>
        </div>
      )}
    </div>
  );
}
