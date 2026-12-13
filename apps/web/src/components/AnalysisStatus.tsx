import {
  CheckCircle,
  Clock,
  CloudSlash,
  SpinnerGap,
  WarningCircle,
} from "@phosphor-icons/react";
import { isProcessingStatus, type ProcessingStatus } from "@/lib/audit-types";

export interface ProcessingStatusMeta {
  label: string;
  description: string;
  badgeClassName: string;
}

const PROCESSING_STATUS_META: Record<ProcessingStatus, ProcessingStatusMeta> = {
  pending: {
    label: "Pending",
    description:
      "The photograph was uploaded and is queued for advisory AI inspection. Analysis has not completed yet.",
    badgeClassName: "border-slate-300 bg-slate-100 text-slate-800",
  },
  processing: {
    label: "Processing",
    description:
      "The photograph is currently being analyzed against the unobstructed counter criterion.",
    badgeClassName: "border-blue-200 bg-blue-50 text-blue-800",
  },
  completed: {
    label: "Completed",
    description:
      "Advisory AI analysis finished. Review the proposed outcome and observation alongside the photograph.",
    badgeClassName: "border-emerald-200 bg-emerald-50 text-emerald-800",
  },
  provider_unavailable: {
    label: "Provider Unavailable",
    description:
      "The AI service is temporarily unavailable. Your photograph has been uploaded successfully. Check again later.",
    badgeClassName: "border-amber-200 bg-amber-50 text-amber-800",
  },
  failed: {
    label: "Analysis Failed",
    description:
      "AI analysis could not complete for this photograph. Upload integrity is unaffected; inspect the photograph directly or check again.",
    badgeClassName: "border-rose-200 bg-rose-50 text-rose-800",
  },
};

export function getProcessingStatusMeta(
  status: ProcessingStatus | string,
): ProcessingStatusMeta {
  if (isProcessingStatus(status)) {
    return PROCESSING_STATUS_META[status];
  }
  return {
    label: "Unrecognized Status",
    description:
      "The backend returned an unrecognized processing state. Do not treat this as a completed assessment.",
    badgeClassName: "border-rose-200 bg-rose-50 text-rose-800",
  };
}

export function ProcessingStatusBadge({
  status,
}: {
  status: ProcessingStatus | string;
}) {
  const meta = getProcessingStatusMeta(status);

  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-medium ${meta.badgeClassName}`}
    >
      {status === "pending" && (
        <Clock size={14} weight="bold" aria-hidden="true" />
      )}
      {status === "processing" && (
        <SpinnerGap
          size={14}
          weight="bold"
          aria-hidden="true"
          className="animate-spin"
        />
      )}
      {status === "completed" && (
        <CheckCircle size={14} weight="bold" aria-hidden="true" />
      )}
      {status === "provider_unavailable" && (
        <CloudSlash size={14} weight="bold" aria-hidden="true" />
      )}
      {(status === "failed" || !isProcessingStatus(status)) && (
        <WarningCircle size={14} weight="bold" aria-hidden="true" />
      )}
      <span>{meta.label}</span>
    </span>
  );
}

interface AnalysisStatusProps {
  status: ProcessingStatus | string;
  onRecheck: () => void;
  isRechecking: boolean;
}

export function AnalysisStatus({
  status,
  onRecheck,
  isRechecking,
}: AnalysisStatusProps) {
  const meta = getProcessingStatusMeta(status);

  return (
    <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-0.5">
          <h3 className="text-sm font-semibold text-slate-900">
            AI Analysis Status
          </h3>
          <p className="text-xs text-slate-500">
            Job execution status (separate from compliance outcome)
          </p>
        </div>
        <ProcessingStatusBadge status={status} />
      </div>

      <p className="text-sm leading-relaxed text-slate-600">{meta.description}</p>

      {status === "processing" && (
        <div
          role="status"
          aria-live="polite"
          className="flex items-center gap-2 rounded-md border border-blue-200 bg-blue-50/70 px-3 py-2 text-xs font-medium text-blue-800"
        >
          <SpinnerGap
            size={15}
            weight="bold"
            aria-hidden="true"
            className="shrink-0 animate-spin"
          />
          <span>Analyzing counter photograph... Use Recheck analysis to fetch updated results.</span>
        </div>
      )}

      <div className="pt-1">
        <button
          type="button"
          onClick={onRecheck}
          disabled={isRechecking}
          className="inline-flex min-h-[38px] items-center justify-center gap-2 rounded-md border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:cursor-not-allowed disabled:opacity-60"
        >
          <SpinnerGap
            size={16}
            weight="bold"
            aria-hidden="true"
            className={isRechecking ? "animate-spin" : "hidden"}
          />
          <span>{isRechecking ? "Checking status..." : "Recheck analysis"}</span>
        </button>
      </div>
    </div>
  );
}
