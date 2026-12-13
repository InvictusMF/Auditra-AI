import {
  CheckCircle,
  Clock,
  Info,
  MagnifyingGlass,
  ShieldWarning,
  SpinnerGap,
  Warning,
  XCircle,
} from "@phosphor-icons/react";
import type { ProposedOutcome } from "@/lib/audit-types";
import type { FindingViewState } from "@/lib/review-state";
import { AnalysisStatus } from "./AnalysisStatus";

interface OutcomePresentation {
  label: string;
  badgeClassName: string;
  panelClassName: string;
}

const OUTCOME_META: Record<ProposedOutcome, OutcomePresentation> = {
  pass: {
    label: "Pass",
    badgeClassName: "border-emerald-200 bg-emerald-50 text-emerald-800",
    panelClassName: "border-emerald-200 bg-emerald-50/40",
  },
  fail: {
    label: "Fail",
    badgeClassName: "border-rose-200 bg-rose-50 text-rose-800",
    panelClassName: "border-rose-200 bg-rose-50/40",
  },
  insufficient_evidence: {
    label: "Insufficient Evidence",
    badgeClassName: "border-amber-200 bg-amber-50 text-amber-800",
    panelClassName: "border-amber-200 bg-amber-50/40",
  },
  needs_review: {
    label: "Needs Review",
    badgeClassName: "border-blue-200 bg-blue-50 text-blue-800",
    panelClassName: "border-blue-200 bg-blue-50/40",
  },
};

export function getOutcomeMeta(outcome: ProposedOutcome): OutcomePresentation {
  return OUTCOME_META[outcome];
}

function OutcomeBadge({ outcome }: { outcome: ProposedOutcome }) {
  const meta = getOutcomeMeta(outcome);
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-md border px-3 py-1 text-sm font-semibold ${meta.badgeClassName}`}
    >
      {outcome === "pass" && (
        <CheckCircle size={16} weight="bold" aria-hidden="true" />
      )}
      {outcome === "fail" && (
        <XCircle size={16} weight="bold" aria-hidden="true" />
      )}
      {outcome === "insufficient_evidence" && (
        <Warning size={16} weight="bold" aria-hidden="true" />
      )}
      {outcome === "needs_review" && (
        <MagnifyingGlass size={16} weight="bold" aria-hidden="true" />
      )}
      <span>{meta.label}</span>
    </span>
  );
}

interface FindingPanelProps {
  findingState: FindingViewState;
  onRecheck: () => void;
  isRechecking: boolean;
}

export function FindingPanel({
  findingState,
  onRecheck,
  isRechecking,
}: FindingPanelProps) {
  if (findingState.status === "loading" || findingState.status === "idle") {
    return (
      <section
        aria-label="Loading AI analysis finding"
        aria-busy="true"
        className="space-y-3 rounded-lg border border-slate-200 bg-white p-5 shadow-xs"
      >
        <div className="flex items-center gap-2 text-sm font-medium text-slate-700">
          <SpinnerGap
            size={16}
            weight="bold"
            aria-hidden="true"
            className="animate-spin text-blue-600"
          />
          <span>Checking AI analysis status...</span>
        </div>
        <div className="h-4 w-3/4 animate-pulse rounded bg-slate-100" />
        <div className="h-16 w-full animate-pulse rounded bg-slate-100" />
      </section>
    );
  }

  if (findingState.status === "not_yet_available") {
    return (
      <section className="space-y-4 rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex items-start gap-2.5">
          <Clock
            size={18}
            weight="bold"
            aria-hidden="true"
            className="mt-0.5 shrink-0 text-slate-600"
          />
          <div className="space-y-1">
            <h3 className="text-sm font-semibold text-slate-900">
              Awaiting analysis record
            </h3>
            <p className="text-sm text-slate-600">{findingState.message}</p>
            <p className="font-mono text-xs text-slate-500">
              Evidence ID: {findingState.evidenceId}
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={onRecheck}
          disabled={isRechecking}
          className="inline-flex min-h-[38px] items-center justify-center gap-2 rounded-md border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 transition-colors hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:opacity-60"
        >
          <span>{isRechecking ? "Checking status..." : "Recheck analysis"}</span>
        </button>
      </section>
    );
  }

  if (findingState.status === "evidence_mismatch") {
    return (
      <section
        role="status"
        aria-live="polite"
        className="space-y-4 rounded-lg border border-amber-200 bg-amber-50/70 p-5 shadow-xs"
      >
        <div className="flex items-start gap-2.5">
          <ShieldWarning
            size={20}
            weight="bold"
            aria-hidden="true"
            className="mt-0.5 shrink-0 text-amber-800"
          />
          <div className="space-y-1.5">
            <h3 className="text-sm font-semibold text-slate-900">
              Waiting for synchronized analysis
            </h3>
            <p className="text-sm text-slate-700">{findingState.message}</p>
            <dl className="grid grid-cols-1 gap-1 pt-1 font-mono text-xs text-slate-700">
              <div>
                <dt className="inline font-semibold">Displayed evidence: </dt>
                <dd className="inline">{findingState.expectedEvidenceId}</dd>
              </div>
              <div>
                <dt className="inline font-semibold">Returned finding evidence: </dt>
                <dd className="inline">{findingState.receivedEvidenceId}</dd>
              </div>
            </dl>
          </div>
        </div>

        <button
          type="button"
          onClick={onRecheck}
          disabled={isRechecking}
          className="inline-flex min-h-[38px] items-center justify-center gap-2 rounded-md border border-amber-300 bg-white px-3.5 py-2 text-sm font-medium text-amber-900 transition-colors hover:bg-amber-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:opacity-60"
        >
          <span>{isRechecking ? "Checking status..." : "Recheck analysis"}</span>
        </button>
      </section>
    );
  }

  if (findingState.status === "error") {
    return (
      <section
        role="alert"
        className="space-y-4 rounded-lg border border-rose-200 bg-white p-5 shadow-xs"
      >
        <div className="flex items-start gap-2.5">
          <ShieldWarning
            size={20}
            weight="bold"
            aria-hidden="true"
            className="mt-0.5 shrink-0 text-rose-700"
          />
          <div className="space-y-1">
            <h3 className="text-sm font-semibold text-slate-900">
              Analysis finding unavailable
            </h3>
            <p className="text-sm text-slate-700">{findingState.message}</p>
            {findingState.detail && (
              <p className="text-xs text-rose-800">{findingState.detail}</p>
            )}
          </div>
        </div>

        <button
          type="button"
          onClick={onRecheck}
          disabled={isRechecking}
          className="inline-flex min-h-[38px] items-center justify-center gap-2 rounded-md border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 transition-colors hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:opacity-60"
        >
          <span>{isRechecking ? "Checking status..." : "Recheck analysis"}</span>
        </button>
      </section>
    );
  }

  const { finding } = findingState;
  const isCompletedValid =
    finding.processing_status === "completed" &&
    finding.proposed_outcome !== null &&
    finding.advisory_only === true;

  return (
    <div className="space-y-4">
      <AnalysisStatus
        status={finding.processing_status}
        onRecheck={onRecheck}
        isRechecking={isRechecking}
      />

      {isCompletedValid && finding.proposed_outcome && (
        <section
          aria-labelledby="ai-finding-heading"
          className={`space-y-4 rounded-lg border p-5 shadow-xs ${
            getOutcomeMeta(finding.proposed_outcome).panelClassName
          }`}
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-0.5">
              <h3
                id="ai-finding-heading"
                className="text-sm font-semibold text-slate-900"
              >
                AI-proposed outcome
              </h3>
              <p className="font-mono text-xs text-slate-600">
                Finding {finding.finding_id} · Evidence {finding.evidence_id}
              </p>
            </div>

            <OutcomeBadge outcome={finding.proposed_outcome} />
          </div>

          <div className="space-y-1.5 rounded-md border border-slate-200/80 bg-white p-4">
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              AI-generated observation
            </p>
            <p className="text-sm leading-relaxed text-slate-800">
              {finding.observation}
            </p>
          </div>

          <div className="flex items-start gap-2 rounded-md border border-slate-200 bg-white/90 px-3.5 py-2.5 text-xs font-medium text-slate-700">
            <Info
              size={15}
              weight="bold"
              aria-hidden="true"
              className="mt-0.5 shrink-0 text-blue-700"
            />
            <span>
              AI advisory only. Final assessment requires human review.
            </span>
          </div>
        </section>
      )}

      {finding.processing_status !== "completed" && (
        <section
          aria-label="Provider or job details"
          className="space-y-3 rounded-lg border border-slate-200 bg-white p-5 shadow-xs"
        >
          <div className="space-y-1">
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Backend status note
            </p>
            <p className="text-sm leading-relaxed text-slate-700">
              {finding.observation}
            </p>
          </div>

          <div className="flex items-start gap-2 rounded-md border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs text-slate-600">
            <Info
              size={15}
              weight="bold"
              aria-hidden="true"
              className="mt-0.5 shrink-0 text-slate-500"
            />
            <span>
              AI advisory only. Final assessment requires human review. No outcome
              is assigned until analysis completes.
            </span>
          </div>
        </section>
      )}
    </div>
  );
}
