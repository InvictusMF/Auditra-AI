import { ArrowCounterClockwise, WarningCircle } from "@phosphor-icons/react";

interface ErrorAlertProps {
  title?: string;
  message: string;
  detail?: string | null;
  requestId?: string | null;
  onRetry?: () => void;
  retryLabel?: string;
  retrying?: boolean;
}

export function ErrorAlert({
  title = "Unable to complete request",
  message,
  detail,
  requestId,
  onRetry,
  retryLabel = "Try again",
  retrying = false,
}: ErrorAlertProps) {
  const showDetail = detail && detail.trim() !== message.trim();

  return (
    <div
      role="alert"
      className="rounded-lg border border-rose-200 bg-rose-50/70 p-4 text-sm text-rose-900"
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex items-start gap-2.5">
          <WarningCircle
            size={19}
            weight="bold"
            aria-hidden="true"
            className="mt-0.5 shrink-0 text-rose-700"
          />
          <div className="min-w-0 space-y-1">
            <p className="font-semibold text-slate-900">{title}</p>
            <p className="text-slate-800">{message}</p>
            {showDetail && <p className="text-xs text-rose-800">{detail}</p>}
            {requestId && (
              <p className="font-mono text-xs text-slate-600">
                Reference: {requestId}
              </p>
            )}
          </div>
        </div>

        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            disabled={retrying}
            className="inline-flex min-h-[38px] shrink-0 items-center justify-center gap-1.5 rounded-md border border-rose-300 bg-white px-3 py-1.5 text-xs font-semibold text-rose-800 transition-colors hover:bg-rose-100 disabled:opacity-60"
          >
            <ArrowCounterClockwise size={14} weight="bold" aria-hidden="true" />
            <span>{retrying ? "Retrying..." : retryLabel}</span>
          </button>
        )}
      </div>
    </div>
  );
}
