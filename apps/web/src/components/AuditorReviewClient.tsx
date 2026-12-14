"use client";

import Link from "next/link";
import {
  ArrowCounterClockwise,
  Camera,
  ClipboardText,
  WarningCircle,
} from "@phosphor-icons/react";
import {
  BATCH_1_AUDIT_ID,
  BATCH_1_OUTLET_ID,
  BATCH_1_RULE_ID,
} from "@/lib/audit-types";
import { useAuditReview } from "@/hooks/useAuditReview";
import { AuditSummary } from "./AuditSummary";
import { EvidenceViewer } from "./EvidenceViewer";
import { FindingPanel } from "./FindingPanel";

export function AuditorReviewClient() {
  const { state, recheck } = useAuditReview(
    BATCH_1_AUDIT_ID,
    BATCH_1_OUTLET_ID,
    BATCH_1_RULE_ID,
  );

  return (
    <div className="space-y-6">
      {state.phase === "initial_loading" && (
        <section
          aria-label="Loading auditor review"
          aria-busy="true"
          className="space-y-4 rounded-lg border border-slate-200 bg-white p-6 shadow-xs"
        >
          <div className="h-5 w-64 animate-pulse rounded bg-slate-200" />
          <div className="grid grid-cols-1 gap-6 pt-2 lg:grid-cols-12">
            <div className="h-72 animate-pulse rounded bg-slate-100 lg:col-span-7" />
            <div className="h-72 animate-pulse rounded bg-slate-100 lg:col-span-5" />
          </div>
        </section>
      )}

      {state.phase === "audit_error" && state.auditError && (
        <section
          role="alert"
          className="rounded-lg border border-rose-200 bg-white p-6 shadow-xs"
        >
          <div className="flex items-start gap-3">
            <WarningCircle
              size={22}
              weight="bold"
              aria-hidden="true"
              className="mt-0.5 shrink-0 text-rose-700"
            />
            <div className="space-y-2">
              <h2 className="text-base font-semibold text-slate-900">
                Unable to load audit for review
              </h2>
              <p className="text-sm text-slate-700">{state.auditError.message}</p>
              {state.auditError.detail && (
                <p className="text-xs text-rose-800">{state.auditError.detail}</p>
              )}
              <div className="pt-2">
                <button
                  type="button"
                  onClick={recheck}
                  disabled={state.isRechecking}
                  className="inline-flex min-h-[38px] items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:opacity-60"
                >
                  <ArrowCounterClockwise
                    size={16}
                    weight="bold"
                    aria-hidden="true"
                  />
                  <span>Retry loading audit</span>
                </button>
              </div>
            </div>
          </div>
        </section>
      )}

      {state.audit && state.rule && (
        <>
          <AuditSummary audit={state.audit} rule={state.rule} />

          {state.auditError && (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
            >
              <span>
                Unable to refresh audit metadata: {state.auditError.message}
              </span>
              <button
                type="button"
                onClick={recheck}
                disabled={state.isRechecking}
                className="rounded-md border border-rose-300 bg-white px-3 py-1 text-xs font-semibold text-rose-800 hover:bg-rose-100"
              >
                Retry
              </button>
            </div>
          )}

          {state.phase === "no_evidence" && (
            <section className="rounded-lg border border-slate-200 bg-white p-8 text-center shadow-xs">
              <div className="mx-auto flex max-w-md flex-col items-center gap-3">
                <span className="flex h-11 w-11 items-center justify-center rounded-full border border-slate-200 bg-slate-50 text-slate-600">
                  <ClipboardText size={22} weight="bold" aria-hidden="true" />
                </span>
                <div className="space-y-1">
                  <h2 className="text-base font-semibold text-slate-900">
                    No evidence has been submitted for this rule yet.
                  </h2>
                  <p className="text-sm text-slate-600">
                    Once the dealer submits a counter photograph for{" "}
                    <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-800">
                      {state.rule.rule_id}
                    </code>
                    , it will appear here directly from the backend.
                  </p>
                </div>
                <div className="flex flex-wrap items-center justify-center gap-3 pt-2">
                  <button
                    type="button"
                    onClick={recheck}
                    disabled={state.isRechecking}
                    className="inline-flex min-h-[38px] items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:opacity-60"
                  >
                    <ArrowCounterClockwise
                      size={16}
                      weight="bold"
                      aria-hidden="true"
                      className={state.isRechecking ? "animate-spin" : ""}
                    />
                    <span>
                      {state.isRechecking ? "Checking..." : "Recheck analysis"}
                    </span>
                  </button>

                  <Link
                    href="/dealer"
                    className="inline-flex min-h-[38px] items-center gap-2 rounded-md border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 transition-colors hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
                  >
                    <Camera size={16} weight="bold" aria-hidden="true" />
                    <span>Go to Dealer Submission</span>
                  </Link>
                </div>
              </div>
            </section>
          )}

          {state.phase === "reviewing" && state.evidenceId && (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="font-mono text-xs text-slate-500 tabular-nums">
                  {state.lastCheckedAt
                    ? `Last checked from backend at ${state.lastCheckedAt}`
                    : "Checking backend..."}
                </p>

                <button
                  type="button"
                  onClick={recheck}
                  disabled={state.isRechecking}
                  className="inline-flex min-h-[38px] items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  <ArrowCounterClockwise
                    size={14}
                    weight="bold"
                    aria-hidden="true"
                    className={state.isRechecking ? "animate-spin" : ""}
                  />
                  <span>
                    {state.isRechecking ? "Checking..." : "Refresh review"}
                  </span>
                </button>
              </div>

              <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-12">
                <div className="lg:col-span-7">
                  <EvidenceViewer
                    auditId={state.audit.audit_id}
                    ruleId={state.rule.rule_id}
                    evidenceId={state.evidenceId}
                    image={state.image}
                    onRecheck={recheck}
                    isRechecking={state.isRechecking}
                  />
                </div>

                <div className="lg:col-span-5">
                  <FindingPanel
                    findingState={state.finding}
                    onRecheck={recheck}
                    isRechecking={state.isRechecking}
                  />
                </div>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
