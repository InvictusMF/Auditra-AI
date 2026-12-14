"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowsClockwise,
  CheckCircle,
  Clock,
  WarningCircle,
} from "@phosphor-icons/react";
import {
  EndpointCheckResult,
  LivenessPayload,
  ReadinessPayload,
  fetchApiLiveness,
  fetchApiReadiness,
  getApiBaseUrl,
  isLocalApiBaseUrl,
} from "@/lib/api";

interface CheckSnapshot {
  isChecking: boolean;
  isWakingUp: boolean;
  liveness: EndpointCheckResult<LivenessPayload> | null;
  readiness: EndpointCheckResult<ReadinessPayload> | null;
}

const LOCAL_HEALTH_TIMEOUT_MS = 4000;
const REMOTE_INITIAL_TIMEOUT_MS = 6000;
const REMOTE_WAKEUP_TIMEOUT_MS = 35000;

function StatusBadge({
  tone,
  label,
}: {
  tone: "checking" | "waking" | "ok" | "unavailable";
  label: string;
}) {
  if (tone === "checking" || tone === "waking") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-md border border-slate-200 bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-700">
        <Clock size={14} weight="bold" aria-hidden="true" />
        <span>{label}</span>
      </span>
    );
  }

  if (tone === "ok") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-md border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-xs font-medium text-emerald-800">
        <CheckCircle size={14} weight="bold" aria-hidden="true" />
        <span>{label}</span>
      </span>
    );
  }

  return (
    <span className="inline-flex items-center gap-1.5 rounded-md border border-rose-200 bg-rose-50 px-2.5 py-1 text-xs font-medium text-rose-800">
      <WarningCircle size={14} weight="bold" aria-hidden="true" />
      <span>{label}</span>
    </span>
  );
}

export function ApiStatusPanel() {
  const apiBaseUrl = getApiBaseUrl();
  const isLocalTarget = isLocalApiBaseUrl(apiBaseUrl);
  const checkGenerationRef = useRef(0);
  const isMountedRef = useRef(true);

  const [snapshot, setSnapshot] = useState<CheckSnapshot>({
    isChecking: true,
    isWakingUp: false,
    liveness: null,
    readiness: null,
  });

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  const runChecks = useCallback(async () => {
    const generation = ++checkGenerationRef.current;
    setSnapshot((prev) => ({
      ...prev,
      isChecking: true,
      isWakingUp: false,
    }));

    const initialTimeoutMs = isLocalTarget
      ? LOCAL_HEALTH_TIMEOUT_MS
      : REMOTE_INITIAL_TIMEOUT_MS;

    const [initialLiveness, initialReadiness] = await Promise.all([
      fetchApiLiveness(initialTimeoutMs),
      fetchApiReadiness(initialTimeoutMs),
    ]);

    if (!isMountedRef.current || generation !== checkGenerationRef.current) {
      return;
    }

    // Remote deployments (such as Render free instances) can cold-start after inactivity.
    // Perform at most one bounded wake-up retry when a remote health check times out.
    const shouldAttemptBoundedWakeup =
      !isLocalTarget &&
      initialLiveness.kind === "network_error" &&
      initialLiveness.timedOut === true;

    if (!shouldAttemptBoundedWakeup) {
      setSnapshot({
        isChecking: false,
        isWakingUp: false,
        liveness: initialLiveness,
        readiness: initialReadiness,
      });
      return;
    }

    setSnapshot({
      isChecking: true,
      isWakingUp: true,
      liveness: initialLiveness,
      readiness: initialReadiness,
    });

    const wokenLiveness = await fetchApiLiveness(REMOTE_WAKEUP_TIMEOUT_MS);
    if (!isMountedRef.current || generation !== checkGenerationRef.current) {
      return;
    }

    const wokenReadiness =
      wokenLiveness.kind === "ok"
        ? await fetchApiReadiness(10000)
        : initialReadiness;

    if (!isMountedRef.current || generation !== checkGenerationRef.current) {
      return;
    }

    setSnapshot({
      isChecking: false,
      isWakingUp: false,
      liveness: wokenLiveness,
      readiness: wokenReadiness,
    });
  }, [isLocalTarget]);

  useEffect(() => {
    void runChecks();
  }, [runChecks]);

  const livenessTone: "checking" | "waking" | "ok" | "unavailable" =
    snapshot.isWakingUp
      ? "waking"
      : snapshot.isChecking && snapshot.liveness === null
        ? "checking"
        : snapshot.liveness?.kind === "ok"
          ? "ok"
          : "unavailable";

  const livenessLabel =
    livenessTone === "waking"
      ? "Waking up"
      : livenessTone === "checking"
        ? "Checking"
        : livenessTone === "ok"
          ? "Reachable"
          : "Unavailable";

  const readinessTone: "checking" | "waking" | "ok" | "unavailable" =
    snapshot.isWakingUp
      ? "waking"
      : snapshot.isChecking && snapshot.readiness === null
        ? "checking"
        : snapshot.readiness?.kind === "ok"
          ? "ok"
          : "unavailable";

  const readinessLabel =
    readinessTone === "waking"
      ? "Waiting"
      : readinessTone === "checking"
        ? "Checking"
        : readinessTone === "ok"
          ? "Ready"
          : "Unavailable";

  return (
    <section
      aria-labelledby="runtime-connectivity-heading"
      className="rounded-lg border border-slate-200 bg-white shadow-xs"
    >
      <div className="flex flex-col gap-3 border-b border-slate-200 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2
            id="runtime-connectivity-heading"
            className="text-base font-semibold text-slate-900"
          >
            Runtime service checks
          </h2>
          <p className="mt-0.5 text-sm text-slate-600">
            Target API base URL:{" "}
            <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-800">
              {apiBaseUrl}
            </code>
          </p>
        </div>

        <button
          type="button"
          onClick={() => void runChecks()}
          disabled={snapshot.isChecking}
          className="inline-flex shrink-0 items-center justify-center gap-2 rounded-md bg-blue-600 px-3.5 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-60"
        >
          <ArrowsClockwise
            size={16}
            weight="bold"
            aria-hidden="true"
            className={snapshot.isChecking ? "animate-spin" : ""}
          />
          <span>
            {snapshot.isWakingUp
              ? "Waking backend..."
              : snapshot.isChecking
                ? "Checking..."
                : "Recheck status"}
          </span>
        </button>
      </div>

      <div className="divide-y divide-slate-200" role="status" aria-live="polite">
        <div className="flex flex-col gap-3 px-5 py-4 sm:flex-row sm:items-start sm:justify-between">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-sm font-semibold text-slate-900">
                API connectivity
              </h3>
              <code className="font-mono text-xs text-slate-600">
                GET /health/live
              </code>
            </div>
            <p className="text-sm text-slate-600">
              Confirms the FastAPI process is reachable. Does not test PostgreSQL.
            </p>
            {snapshot.isWakingUp && (
              <p className="text-xs font-medium text-slate-700">
                Backend is waking from inactivity. Waiting once for startup response...
              </p>
            )}
            {!snapshot.isWakingUp && snapshot.liveness?.kind === "ok" && (
              <p className="font-mono text-xs text-slate-700 tabular-nums">
                Service {snapshot.liveness.payload.service} v
                {snapshot.liveness.payload.version} responded HTTP{" "}
                {snapshot.liveness.httpStatus} at {snapshot.liveness.checkedAt}
              </p>
            )}
            {!snapshot.isWakingUp && snapshot.liveness && snapshot.liveness.kind !== "ok" && (
              <p className="text-xs font-medium text-rose-800">
                {snapshot.liveness.message}{" "}
                {isLocalTarget ? (
                  <>
                    Start the backend with{" "}
                    <code className="rounded bg-rose-50 px-1 py-0.5 font-mono text-rose-900">
                      uv run uvicorn auditra.main:app --reload
                    </code>{" "}
                    from <code className="font-mono">backend/</code>.
                  </>
                ) : (
                  "The hosted API did not respond in time or rejected the request. Click Recheck status to retry."
                )}
              </p>
            )}
          </div>
          <div className="shrink-0">
            <StatusBadge tone={livenessTone} label={livenessLabel} />
          </div>
        </div>

        <div className="flex flex-col gap-3 px-5 py-4 sm:flex-row sm:items-start sm:justify-between">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-sm font-semibold text-slate-900">
                Database readiness
              </h3>
              <code className="font-mono text-xs text-slate-600">
                GET /health/ready
              </code>
            </div>
            <p className="text-sm text-slate-600">
              Runs a bounded PostgreSQL query check through the API.
            </p>
            {snapshot.isWakingUp && (
              <p className="text-xs font-medium text-slate-700">
                Waiting for API startup before rechecking PostgreSQL readiness...
              </p>
            )}
            {!snapshot.isWakingUp && snapshot.readiness?.kind === "ok" && (
              <p className="font-mono text-xs text-slate-700 tabular-nums">
                PostgreSQL {snapshot.readiness.payload.database} (HTTP{" "}
                {snapshot.readiness.httpStatus}) at{" "}
                {snapshot.readiness.checkedAt}
              </p>
            )}
            {!snapshot.isWakingUp && snapshot.readiness?.kind === "http_error" && (
              <p className="text-xs font-medium text-rose-800">
                {snapshot.readiness.message}{" "}
                {snapshot.readiness.detail ??
                  "Ensure PostgreSQL is running and backend/.env matches it."}
              </p>
            )}
            {!snapshot.isWakingUp && snapshot.readiness?.kind === "network_error" && (
              <p className="text-xs font-medium text-rose-800">
                {snapshot.readiness.message} Readiness cannot be verified while
                the API is unreachable.
              </p>
            )}
          </div>
          <div className="shrink-0">
            <StatusBadge tone={readinessTone} label={readinessLabel} />
          </div>
        </div>
      </div>
    </section>
  );
}
