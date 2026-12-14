"use client";

import { useEffect, useRef, useState } from "react";
import {
  ArrowsClockwise,
  ArrowsOutSimple,
  ImageBroken,
  Lock,
  X,
} from "@phosphor-icons/react";
import type { EvidenceImageState } from "@/lib/review-state";

interface EvidenceViewerProps {
  auditId: string;
  ruleId: string;
  evidenceId: string;
  image: EvidenceImageState;
  onRecheck: () => void;
  isRechecking: boolean;
}

export function EvidenceViewer({
  auditId,
  ruleId,
  evidenceId,
  image,
  onRecheck,
  isRechecking,
}: EvidenceViewerProps) {
  const [isEnlarged, setIsEnlarged] = useState(false);
  const enlargeButtonRef = useRef<HTMLButtonElement | null>(null);
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const wasEnlargedRef = useRef(false);

  useEffect(() => {
    if (isEnlarged) {
      wasEnlargedRef.current = true;
      closeButtonRef.current?.focus();
    } else if (wasEnlargedRef.current) {
      wasEnlargedRef.current = false;
      enlargeButtonRef.current?.focus();
    }
  }, [isEnlarged]);

  useEffect(() => {
    if (!isEnlarged) {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setIsEnlarged(false);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [isEnlarged]);

  useEffect(() => {
    if (image.status !== "loaded") {
      setIsEnlarged(false);
    }
  }, [image.status]);

  return (
    <section
      aria-labelledby="evidence-viewer-heading"
      className="flex flex-col rounded-lg border border-slate-200 bg-white shadow-xs"
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 px-5 py-4">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2
              id="evidence-viewer-heading"
              className="text-base font-semibold text-slate-900"
            >
              Submitted Evidence Photograph
            </h2>
            <span className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-600">
              <Lock size={12} weight="bold" aria-hidden="true" />
              <span>Private stream</span>
            </span>
          </div>
          <p className="break-all font-mono text-xs text-slate-600">
            Evidence ID: <span className="font-semibold text-slate-900">{evidenceId}</span>
          </p>
        </div>

        {image.status === "loaded" && (
          <button
            ref={enlargeButtonRef}
            type="button"
            onClick={() => setIsEnlarged(true)}
            className="inline-flex min-h-[38px] items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
          >
            <ArrowsOutSimple size={14} weight="bold" aria-hidden="true" />
            <span>Enlarge</span>
          </button>
        )}
      </div>

      <div className="p-5">
        {image.status === "loading" || image.status === "idle" ? (
          <div
            aria-busy="true"
            aria-label="Loading private evidence photograph"
            className="flex min-h-[300px] flex-col items-center justify-center gap-2 rounded-md border border-slate-200 bg-slate-100 p-6"
          >
            <div className="h-40 w-full max-w-md animate-pulse rounded bg-slate-200" />
            <p className="text-xs font-medium text-slate-600">
              Retrieving private photograph from backend...
            </p>
          </div>
        ) : image.status === "error" ? (
          <div
            role="alert"
            className="flex min-h-[260px] flex-col items-center justify-center gap-3 rounded-md border border-rose-200 bg-rose-50/70 p-6 text-center"
          >
            <ImageBroken
              size={28}
              weight="bold"
              aria-hidden="true"
              className="text-rose-700"
            />
            <div className="space-y-1">
              <p className="text-sm font-semibold text-slate-900">
                Unable to retrieve evidence photograph
              </p>
              <p className="max-w-md text-xs text-slate-700">{image.message}</p>
              {image.detail && (
                <p className="text-xs text-rose-800">{image.detail}</p>
              )}
            </div>
            <button
              type="button"
              onClick={onRecheck}
              disabled={isRechecking}
              className="inline-flex min-h-[36px] items-center gap-1.5 rounded-md border border-rose-300 bg-white px-3 py-1.5 text-xs font-semibold text-rose-800 transition-colors hover:bg-rose-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:opacity-60"
            >
              <ArrowsClockwise size={14} weight="bold" aria-hidden="true" />
              <span>Retry image retrieval</span>
            </button>
          </div>
        ) : (
          <div className="overflow-hidden rounded-md border border-slate-200 bg-slate-900/5 p-3">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={image.objectUrl}
              alt={`Submitted counter photograph for audit ${auditId}, rule ${ruleId}, evidence ${image.evidenceId}`}
              className="max-h-[480px] w-full rounded object-contain"
            />
          </div>
        )}
      </div>

      <dl className="grid grid-cols-1 gap-3 border-t border-slate-200 bg-slate-50/70 px-5 py-3.5 text-xs sm:grid-cols-3">
        <div>
          <dt className="font-medium text-slate-500">Audit ID</dt>
          <dd className="break-all font-mono text-slate-800">{auditId}</dd>
        </div>
        <div>
          <dt className="font-medium text-slate-500">Rule ID</dt>
          <dd className="break-all font-mono text-slate-800">{ruleId}</dd>
        </div>
        <div>
          <dt className="font-medium text-slate-500">Media Type</dt>
          <dd className="font-mono text-slate-800">
            {image.status === "loaded" ? image.contentType : "Private image"}
          </dd>
        </div>
      </dl>

      {isEnlarged && image.status === "loaded" && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={`Enlarged evidence photograph ${image.evidenceId}`}
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4"
          onClick={() => setIsEnlarged(false)}
        >
          <div
            className="relative flex max-h-[92dvh] w-full max-w-5xl flex-col overflow-hidden rounded-lg border border-slate-700 bg-slate-900 shadow-xl"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3 text-slate-100">
              <span className="truncate font-mono text-xs">
                {image.evidenceId}
              </span>
              <button
                ref={closeButtonRef}
                type="button"
                onClick={() => setIsEnlarged(false)}
                className="inline-flex h-10 w-10 items-center justify-center rounded-md text-slate-300 hover:bg-slate-800 hover:text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-500"
                aria-label="Close enlarged photograph"
              >
                <X size={18} weight="bold" aria-hidden="true" />
              </button>
            </div>
            <div className="flex flex-1 items-center justify-center overflow-auto p-4">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={image.objectUrl}
                alt={`Enlarged counter photograph ${image.evidenceId}`}
                className="max-h-[80dvh] w-full object-contain"
              />
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
