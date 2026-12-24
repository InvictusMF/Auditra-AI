"use client";

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Calculator, ChartBar } from "@phosphor-icons/react";
import { listAudits } from "@/lib/api";
import {
  getAnalyticsCategories,
  getAnalyticsCorrectiveActions,
  getAnalyticsDrilldown,
  getAnalyticsOverview,
  getAnalyticsRankings,
  getAnalyticsTrends,
  listCorrectiveTasks,
  simulateAuditScore,
} from "@/lib/api-b3";
import { isValidIstDateString } from "@/lib/audit-b3-helpers";
import { useRoleGuard } from "@/lib/auth-context";
import type { AuditSummaryDto } from "@/lib/contracts-b2";
import {
  GRADE_POLICY_NOTE,
  formatScoreOrDash,
  type AnalyticsCategoryRowDto,
  type AnalyticsCorrectiveActionsDto,
  type AnalyticsDrilldownRowDto,
  type AnalyticsOverviewDto,
  type AnalyticsRankingsDto,
  type AnalyticsTrendRowDto,
  type CorrectiveTaskDto,
  type SimulateScoreResponseDto,
} from "@/lib/contracts-b3";
import { formatIstDateTime } from "@/lib/datetime";
import { AppShell } from "@/components/shell/AppShell";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { TableSkeleton, WorkspaceSkeleton } from "@/components/ui/Skeleton";
import { AuditStatusBadge, StatusBadge } from "@/components/ui/StatusBadge";

const ALL_ROLES = ["ADMIN", "AUDITOR", "DEALER"] as const;

function AnalyticsContent() {
  const { ready, account } = useRoleGuard(ALL_ROLES);
  const router = useRouter();
  const searchParams = useSearchParams();

  const [region, setRegion] = useState(searchParams.get("region") ?? "");
  const [outletId, setOutletId] = useState(searchParams.get("outlet_id") ?? "");
  const [checklistId, setChecklistId] = useState(searchParams.get("checklist_id") ?? "");
  const [checklistVersion, setChecklistVersion] = useState(searchParams.get("checklist_version") ?? "");
  const [startDate, setStartDate] = useState(searchParams.get("start_date") ?? "");
  const [endDate, setEndDate] = useState(searchParams.get("end_date") ?? "");

  const [overview, setOverview] = useState<AnalyticsOverviewDto | null>(null);
  const [categories, setCategories] = useState<AnalyticsCategoryRowDto[]>([]);
  const [trends, setTrends] = useState<AnalyticsTrendRowDto[]>([]);
  const [trendsNotice, setTrendsNotice] = useState<string | null>(null);
  const [rankings, setRankings] = useState<AnalyticsRankingsDto | null>(null);
  const [rankingsNotice, setRankingsNotice] = useState<string | null>(null);
  const [corrective, setCorrective] = useState<AnalyticsCorrectiveActionsDto | null>(null);
  const [drilldown, setDrilldown] = useState<AnalyticsDrilldownRowDto[]>([]);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const reqGenRef = useRef(0);

  // Simulator state (AUDITOR / ADMIN only)
  const [simAudits, setSimAudits] = useState<AuditSummaryDto[]>([]);
  const [simAuditId, setSimAuditId] = useState("");
  const [simTasks, setSimTasks] = useState<CorrectiveTaskDto[]>([]);
  const [selectedTaskIds, setSelectedTaskIds] = useState<string[]>([]);
  const [simResult, setSimResult] = useState<SimulateScoreResponseDto | null>(null);
  const [simBusy, setSimBusy] = useState(false);
  const [simError, setSimError] = useState<string | null>(null);
  const simGenRef = useRef(0);

  const loadAnalytics = useCallback(
    async (signal?: AbortSignal) => {
      if (!account) {
        return;
      }
      if (startDate && !isValidIstDateString(startDate)) {
        setError("Start date must be a valid YYYY-MM-DD IST date.");
        return;
      }
      if (endDate && !isValidIstDateString(endDate)) {
        setError("End date must be a valid YYYY-MM-DD IST date.");
        return;
      }
      const gen = ++reqGenRef.current;
      setLoading(true);
      setError(null);
      setTrendsNotice(null);
      setRankingsNotice(null);

      const filters = {
        region: region.trim() || undefined,
        outlet_id: account.role === "DEALER" ? undefined : outletId.trim() || undefined,
        checklist_id: checklistId.trim() || undefined,
        checklist_version: checklistVersion.trim() || undefined,
        start_date: startDate || undefined,
        end_date: endDate || undefined,
      };

      const promises = [
        getAnalyticsOverview(filters, { signal }),
        getAnalyticsCategories(filters, { signal }),
        getAnalyticsTrends(filters, { signal }),
        getAnalyticsCorrectiveActions(filters.outlet_id, { signal }),
        getAnalyticsDrilldown(filters, { signal }),
      ] as const;

      const rankPromise =
        account.role === "DEALER"
          ? Promise.resolve(null)
          : getAnalyticsRankings(
              {
                region: filters.region,
                checklist_id: filters.checklist_id,
                checklist_version: filters.checklist_version,
                start_date: filters.start_date,
                end_date: filters.end_date,
              },
              { signal },
            );

      const [ovRes, catRes, trRes, caRes, ddRes] = await Promise.all(promises);
      const rkRes = await rankPromise;

      if (signal?.aborted || gen !== reqGenRef.current) {
        return;
      }
      setLoading(false);

      if (ovRes.kind === "ok") {
        setOverview(ovRes.payload);
      } else {
        setError(ovRes.message);
      }
      if (catRes.kind === "ok") {
        setCategories(catRes.payload);
      }
      if (trRes.kind === "ok") {
        setTrends(trRes.payload);
      } else if (trRes.kind === "http_error" && trRes.httpStatus === 409) {
        setTrends([]);
        setTrendsNotice(
          "Filter to a single compatible checklist ID and version to view cross-date score trends.",
        );
      }
      if (rkRes) {
        if (rkRes.kind === "ok") {
          setRankings(rkRes.payload);
        } else if (rkRes.kind === "http_error" && rkRes.httpStatus === 409) {
          setRankings(null);
          setRankingsNotice(
            "Filter to a single compatible checklist ID and version to compare outlet rankings.",
          );
        }
      } else {
        setRankings(null);
      }
      if (caRes.kind === "ok") {
        setCorrective(caRes.payload);
      }
      if (ddRes.kind === "ok") {
        setDrilldown(ddRes.payload);
      }
    },
    [account, checklistId, checklistVersion, endDate, outletId, region, startDate],
  );

  useEffect(() => {
    if (!ready || !account) {
      return;
    }
    const controller = new AbortController();
    void loadAnalytics(controller.signal);
    return () => controller.abort();
  }, [account, loadAnalytics, ready]);

  // Load candidate audits for simulator (ADMIN, assigned AUDITOR, and DEALER own post-baseline audits)
  useEffect(() => {
    if (!ready || !account) {
      return;
    }
    const controller = new AbortController();
    void listAudits({ page: 1, page_size: 50 }, { signal: controller.signal }).then((res) => {
      if (controller.signal.aborted || res.kind !== "ok") {
        return;
      }
      const eligible = res.payload.items.filter(
        (a) => a.status === "correction_open" || a.status === "closed",
      );
      setSimAudits(eligible);
      if (eligible.length > 0) {
        setSimAuditId((prev) => prev || eligible[0].audit_id);
      }
    });
    return () => controller.abort();
  }, [account, ready]);

  useEffect(() => {
    if (!simAuditId || !account) {
      setSimTasks([]);
      return;
    }
    const controller = new AbortController();
    setSelectedTaskIds([]);
    setSimResult(null);
    void listCorrectiveTasks({ audit_id: simAuditId }, { signal: controller.signal }).then((res) => {
      if (!controller.signal.aborted && res.kind === "ok") {
        setSimTasks(res.payload.filter((t) => t.status !== "resolved"));
      }
    });
    return () => controller.abort();
  }, [account, simAuditId]);

  const applyFiltersToUrl = (e: React.FormEvent) => {
    e.preventDefault();
    const sp = new URLSearchParams();
    if (region.trim()) sp.set("region", region.trim());
    if (outletId.trim() && account?.role !== "DEALER") sp.set("outlet_id", outletId.trim());
    if (checklistId.trim()) sp.set("checklist_id", checklistId.trim());
    if (checklistVersion.trim()) sp.set("checklist_version", checklistVersion.trim());
    if (startDate) sp.set("start_date", startDate);
    if (endDate) sp.set("end_date", endDate);
    const qs = sp.toString();
    router.replace(qs ? `/analytics?${qs}` : "/analytics");
  };

  const resetFilters = () => {
    setRegion("");
    setOutletId("");
    setChecklistId("");
    setChecklistVersion("");
    setStartDate("");
    setEndDate("");
    router.replace("/analytics");
  };

  const handleRunSimulation = async () => {
    if (!simAuditId || simBusy) {
      return;
    }
    const gen = ++simGenRef.current;
    setSimBusy(true);
    setSimError(null);
    const res = await simulateAuditScore({
      auditId: simAuditId,
      markTaskIdsVerified: selectedTaskIds,
    });
    if (gen !== simGenRef.current) {
      return;
    }
    setSimBusy(false);
    if (res.kind === "ok") {
      setSimResult(res.payload);
      return;
    }
    setSimError(res.message);
  };

  if (!ready || !account) {
    return (
      <main className="mx-auto max-w-6xl px-4 py-10">
        <WorkspaceSkeleton label="Loading analytics workspace" />
      </main>
    );
  }

  return (
    <AppShell
      title="Compliance Analytics"
      subtitle={
        account.role === "DEALER"
          ? "Your outlet's published baseline and current compliance scores using Asia/Kolkata (IST) reporting windows."
          : "Cohort compliance KPIs, IST trends, tie-aware outlet rankings, drilldowns, and read-only score simulation."
      }
      breadcrumbs={[{ label: "Analytics" }]}
    >
      {/* Filters */}
      <form
        onSubmit={applyFiltersToUrl}
        className="grid grid-cols-1 gap-3 rounded-lg border border-slate-200 bg-white p-4 shadow-xs sm:grid-cols-2 lg:grid-cols-6"
      >
        <label className="space-y-1 text-xs">
          <span className="font-medium text-slate-700">Region</span>
          <input
            type="text"
            value={region}
            onChange={(e) => setRegion(e.target.value)}
            placeholder="All regions"
            className="w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-slate-900"
          />
        </label>
        {account.role !== "DEALER" && (
          <label className="space-y-1 text-xs">
            <span className="font-medium text-slate-700">Outlet ID</span>
            <input
              type="text"
              value={outletId}
              onChange={(e) => setOutletId(e.target.value)}
              placeholder="All outlets"
              className="w-full rounded-md border border-slate-300 px-2.5 py-1.5 font-mono text-slate-900"
            />
          </label>
        )}
        <label className="space-y-1 text-xs">
          <span className="font-medium text-slate-700">Checklist ID</span>
          <input
            type="text"
            value={checklistId}
            onChange={(e) => setChecklistId(e.target.value)}
            placeholder="Any checklist"
            className="w-full rounded-md border border-slate-300 px-2.5 py-1.5 font-mono text-slate-900"
          />
        </label>
        <label className="space-y-1 text-xs">
          <span className="font-medium text-slate-700">Version</span>
          <input
            type="text"
            value={checklistVersion}
            onChange={(e) => setChecklistVersion(e.target.value)}
            placeholder="e.g. 1.0.0"
            className="w-full rounded-md border border-slate-300 px-2.5 py-1.5 font-mono text-slate-900"
          />
        </label>
        <label className="space-y-1 text-xs">
          <span className="font-medium text-slate-700">Start Date (IST)</span>
          <input
            type="date"
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
            className="w-full rounded-md border border-slate-300 px-2.5 py-1.5 font-mono text-slate-900"
          />
        </label>
        <label className="space-y-1 text-xs">
          <span className="font-medium text-slate-700">End Date (IST)</span>
          <input
            type="date"
            value={endDate}
            onChange={(e) => setEndDate(e.target.value)}
            className="w-full rounded-md border border-slate-300 px-2.5 py-1.5 font-mono text-slate-900"
          />
        </label>
        <div className="flex flex-wrap items-center gap-2 sm:col-span-2 lg:col-span-6">
          <button
            type="submit"
            className="inline-flex min-h-[36px] items-center rounded-md bg-blue-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-blue-700"
          >
            Apply Filters
          </button>
          <button
            type="button"
            onClick={resetFilters}
            className="inline-flex min-h-[36px] items-center rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Reset
          </button>
          <span className="text-[11px] text-slate-500">{GRADE_POLICY_NOTE}</span>
        </div>
      </form>

      {error && <ErrorAlert message={error} onRetry={() => void loadAnalytics()} />}

      {loading ? (
        <TableSkeleton rows={4} />
      ) : (
        <div className="space-y-6">
          {/* Overview KPIs */}
          {overview && (
            <section
              aria-label="Overview metrics"
              className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-6"
            >
              <div className="rounded-lg border border-slate-200 bg-white p-4">
                <p className="text-xs text-slate-600">Scored Audits</p>
                <p className="mt-1 font-mono text-2xl font-semibold tabular-nums text-slate-900">
                  {overview.scored_audits}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-white p-4">
                <p className="text-xs text-slate-600">Avg Original</p>
                <p className="mt-1 font-mono text-2xl font-semibold tabular-nums text-slate-900">
                  {formatScoreOrDash(overview.average_original_score)}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-white p-4">
                <p className="text-xs text-slate-600">Avg Current</p>
                <p className="mt-1 font-mono text-2xl font-semibold tabular-nums text-blue-700">
                  {formatScoreOrDash(overview.average_current_score)}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-white p-4">
                <p className="text-xs text-slate-600">Open Tasks</p>
                <p className="mt-1 font-mono text-2xl font-semibold tabular-nums text-slate-900">
                  {overview.open_tasks}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-white p-4">
                <p className="text-xs text-slate-600">Resolved Tasks</p>
                <p className="mt-1 font-mono text-2xl font-semibold tabular-nums text-emerald-700">
                  {overview.resolved_tasks}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-white p-4">
                <p className="text-xs text-slate-600">Overdue Tasks</p>
                <p
                  className={`mt-1 font-mono text-2xl font-semibold tabular-nums ${
                    overview.overdue_tasks > 0 ? "text-rose-700" : "text-slate-900"
                  }`}
                >
                  {overview.overdue_tasks}
                </p>
              </div>
            </section>
          )}

          {/* Corrective Actions Breakdown */}
          {corrective && (
            <section className="rounded-lg border border-slate-200 bg-white p-4 shadow-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-slate-900">
                  Corrective Action Closure
                </h2>
                <span className="font-mono text-xs tabular-nums text-slate-700">
                  Closure rate: {formatScoreOrDash(corrective.closure_rate_pct)} ({corrective.by_status.resolved}/{corrective.total_tasks})
                </span>
              </div>
              <div className="mt-3 grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
                <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
                  <span className="text-slate-600">Open:</span>{" "}
                  <strong className="font-mono tabular-nums text-slate-900">{corrective.by_status.open}</strong>
                </div>
                <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
                  <span className="text-slate-600">In Progress:</span>{" "}
                  <strong className="font-mono tabular-nums text-slate-900">{corrective.by_status.in_progress}</strong>
                </div>
                <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
                  <span className="text-slate-600">Awaiting Verify:</span>{" "}
                  <strong className="font-mono tabular-nums text-slate-900">{corrective.by_status.awaiting_verification}</strong>
                </div>
                <div className="rounded border border-slate-200 bg-slate-50 px-3 py-2">
                  <span className="text-slate-600">Resolved:</span>{" "}
                  <strong className="font-mono tabular-nums text-emerald-700">{corrective.by_status.resolved}</strong>
                </div>
              </div>
            </section>
          )}

          {/* Severity Categories Table */}
          <section className="rounded-lg border border-slate-200 bg-white p-4 shadow-xs">
            <h2 className="text-sm font-semibold text-slate-900">
              Failure Breakdown (grouped by rule severity in server API)
            </h2>
            {categories.length === 0 ? (
              <div className="mt-3">
                <EmptyState
                  title="No category data for selected filters"
                  description="Approved baseline audits appear here once completed."
                  icon={<ChartBar size={20} weight="bold" aria-hidden="true" />}
                />
              </div>
            ) : (
              <div
                tabIndex={0}
                role="region"
                aria-label="Compliance outcomes by rule severity table"
                className="mt-3 overflow-x-auto rounded focus:outline-none focus:ring-2 focus:ring-blue-500"
              >
                <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                  <caption className="sr-only">Compliance outcomes by rule severity</caption>
                  <thead className="bg-slate-50 font-semibold text-slate-600">
                    <tr>
                      <th scope="col" className="px-3 py-2">Severity Group</th>
                      <th scope="col" className="px-3 py-2 text-right">Pass</th>
                      <th scope="col" className="px-3 py-2 text-right">Fail</th>
                      <th scope="col" className="px-3 py-2 text-right">N/A</th>
                      <th scope="col" className="px-3 py-2 text-right">Repeat Fails</th>
                      <th scope="col" className="px-3 py-2 text-right">Pass Rate</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200">
                    {categories.map((c) => (
                      <tr key={c.category}>
                        <td className="px-3 py-2 font-medium capitalize text-slate-900">{c.category}</td>
                        <td className="px-3 py-2 text-right font-mono tabular-nums">{c.pass}</td>
                        <td className="px-3 py-2 text-right font-mono tabular-nums text-rose-700">{c.fail}</td>
                        <td className="px-3 py-2 text-right font-mono tabular-nums text-slate-500">{c.not_applicable}</td>
                        <td className="px-3 py-2 text-right font-mono tabular-nums text-amber-800">{c.repeat_fails}</td>
                        <td className="px-3 py-2 text-right font-mono tabular-nums font-semibold">{formatScoreOrDash(c.pass_rate_pct)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* IST Trends */}
          <section className="rounded-lg border border-slate-200 bg-white p-4 shadow-xs">
            <h2 className="text-sm font-semibold text-slate-900">
              Score Trends by IST Date
            </h2>
            {trendsNotice && (
              <p className="mt-2 rounded border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                {trendsNotice}
              </p>
            )}
            {trends.length === 0 ? (
              !trendsNotice && (
                <p className="mt-2 text-xs text-slate-500">No trend buckets match this cohort.</p>
              )
            ) : (
              <div
                tabIndex={0}
                role="region"
                aria-label="Daily IST score averages table"
                className="mt-3 overflow-x-auto rounded focus:outline-none focus:ring-2 focus:ring-blue-500"
              >
                <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                  <caption className="sr-only">Daily IST original and current score averages</caption>
                  <thead className="bg-slate-50 font-semibold text-slate-600">
                    <tr>
                      <th scope="col" className="px-3 py-2">IST Date</th>
                      <th scope="col" className="px-3 py-2 text-right">Audits</th>
                      <th scope="col" className="px-3 py-2 text-right">Avg Original</th>
                      <th scope="col" className="px-3 py-2 text-right">Avg Current</th>
                      <th scope="col" className="px-3 py-2">Visual Scale</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200">
                    {trends.map((row) => {
                      const pct = Math.max(0, Math.min(100, Number(row.average_current_score ?? 0)));
                      return (
                        <tr key={row.ist_date}>
                          <td className="px-3 py-2 font-mono text-slate-900">{row.ist_date}</td>
                          <td className="px-3 py-2 text-right font-mono tabular-nums">{row.audit_count}</td>
                          <td className="px-3 py-2 text-right font-mono tabular-nums">{formatScoreOrDash(row.average_original_score)}</td>
                          <td className="px-3 py-2 text-right font-mono tabular-nums font-semibold text-blue-700">{formatScoreOrDash(row.average_current_score)}</td>
                          <td className="px-3 py-2 w-44">
                            <div className="h-2.5 w-full rounded bg-slate-100" aria-hidden="true">
                              <div className="h-full rounded bg-blue-600" style={{ width: `${pct}%` }} />
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* Outlet Rankings (Strictly hidden from DEALER) */}
          {account.role !== "DEALER" && (
            <section className="rounded-lg border border-slate-200 bg-white p-4 shadow-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-slate-900">
                  Outlet Rankings — Baseline Original Score (Competition Ties)
                </h2>
                <span className="text-[11px] text-slate-500">
                  Ranked by immutable approved original score (1, 1, 3 ties)
                </span>
              </div>
              {rankingsNotice && (
                <p className="mt-2 rounded border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                  {rankingsNotice}
                </p>
              )}
              {rankings && rankings.rankings.length > 0 ? (
                <div
                  tabIndex={0}
                  role="region"
                  aria-label="Outlet rankings by baseline original score table"
                  className="mt-3 overflow-x-auto rounded focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                    <caption className="sr-only">Outlet rankings by immutable baseline original score</caption>
                    <thead className="bg-slate-50 font-semibold text-slate-600">
                      <tr>
                        <th scope="col" className="px-3 py-2">Rank</th>
                        <th scope="col" className="px-3 py-2">Outlet</th>
                        <th scope="col" className="px-3 py-2">Region</th>
                        <th scope="col" className="px-3 py-2 text-right">Original</th>
                        <th scope="col" className="px-3 py-2 text-right">Current</th>
                        <th scope="col" className="px-3 py-2 text-right">Regional Avg (Original)</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200">
                      {rankings.rankings.map((rk) => (
                        <tr key={`${rk.outlet_id}-${rk.audit_id}`}>
                          <td className="px-3 py-2 font-mono font-semibold tabular-nums">#{rk.rank}</td>
                          <td className="px-3 py-2">
                            <span className="font-medium text-slate-900">{rk.outlet_name}</span>{" "}
                            <span className="font-mono text-slate-500">({rk.outlet_code})</span>
                          </td>
                          <td className="px-3 py-2 text-slate-700">{rk.region ?? "Unassigned"}</td>
                          <td className="px-3 py-2 text-right font-mono tabular-nums font-semibold text-blue-700">{formatScoreOrDash(rk.original_score)}</td>
                          <td className="px-3 py-2 text-right font-mono tabular-nums">{formatScoreOrDash(rk.current_score)}</td>
                          <td className="px-3 py-2 text-right font-mono tabular-nums text-slate-600">{formatScoreOrDash(rk.regional_average_original_score ?? rk.regional_average_current_score)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                !rankingsNotice && (
                  <p className="mt-2 text-xs text-slate-500">No ranked outlets match this cohort.</p>
                )
              )}
            </section>
          )}

          {/* Read-Only What-If Simulator (ADMIN, assigned AUDITOR, and DEALER own post-baseline audits) */}
          {true && (
            <section
              aria-label="Read-only score what-if simulator"
              className="space-y-3 rounded-lg border border-blue-200 bg-blue-50/40 p-5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Calculator size={18} weight="bold" className="text-blue-700" aria-hidden="true" />
                  <div>
                    <h2 className="text-sm font-semibold text-slate-900">
                      Read-Only What-If Score Simulator
                    </h2>
                    <p className="text-xs text-slate-600">
                      Preview cannot alter official scores, tasks, or baseline records (zero database writes).
                    </p>
                  </div>
                </div>
                <StatusBadge tone="info" label="Read-Only Preview" />
              </div>

              {simAudits.length === 0 ? (
                <p className="text-xs text-slate-600">
                  No baseline-approved audits are available to simulate yet.
                </p>
              ) : (
                <>
                  <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end">
                    <label className="block w-full min-w-0 space-y-1 text-xs sm:w-auto sm:max-w-md sm:flex-1">
                      <span className="font-medium text-slate-700">Audit</span>
                      <select
                        value={simAuditId}
                        onChange={(e) => setSimAuditId(e.target.value)}
                        className="block min-h-[38px] w-full min-w-0 max-w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs text-slate-900"
                      >
                        {simAudits.map((a) => (
                          <option key={a.audit_id} value={a.audit_id}>
                            {a.audit_id} — {a.outlet_name} ({a.status})
                          </option>
                        ))}
                      </select>
                    </label>
                    <button
                      type="button"
                      disabled={simBusy || !simAuditId}
                      onClick={() => void handleRunSimulation()}
                      className="inline-flex min-h-[38px] shrink-0 items-center justify-center rounded-md bg-blue-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                    >
                      {simBusy ? "Calculating..." : "Simulate Selected Fixes"}
                    </button>
                  </div>

                  {simTasks.length > 0 && (
                    <fieldset className="space-y-1.5">
                      <legend className="text-xs font-medium text-slate-700">
                        Select unresolved tasks to simulate as verified:
                      </legend>
                      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                        {simTasks.map((tk) => (
                          <label
                            key={tk.task_id}
                            className="flex items-start gap-2 rounded border border-slate-200 bg-white px-3 py-2 text-xs"
                          >
                            <input
                              type="checkbox"
                              checked={selectedTaskIds.includes(tk.task_id)}
                              onChange={(e) => {
                                setSelectedTaskIds((prev) =>
                                  e.target.checked
                                    ? [...prev, tk.task_id]
                                    : prev.filter((id) => id !== tk.task_id),
                                );
                              }}
                              className="mt-0.5 h-4 w-4 rounded border-slate-300 text-blue-600"
                            />
                            <span>
                              <strong className="font-mono">{tk.rule_id}</strong> (wt {tk.weight_snapshot}) — {tk.instruction}
                            </span>
                          </label>
                        ))}
                      </div>
                    </fieldset>
                  )}

                  {simError && <ErrorAlert message={simError} />}

                  {simResult && (
                    <div className="grid grid-cols-1 gap-3 rounded-md border border-blue-200 bg-white p-3 text-xs sm:grid-cols-2">
                      <div>
                        <p className="font-medium text-slate-600">Official Current Score</p>
                        <p className="mt-0.5 font-mono text-lg font-semibold tabular-nums text-slate-900">
                          {formatScoreOrDash(simResult.baseline_score.current_score_display)}{" "}
                          <span className="text-xs font-normal text-slate-600">
                            ({simResult.baseline_score.current_grade ?? "—"})
                          </span>
                        </p>
                      </div>
                      <div>
                        <p className="font-medium text-blue-800">Simulated Score (Read-Only)</p>
                        <p className="mt-0.5 font-mono text-lg font-semibold tabular-nums text-blue-700">
                          {formatScoreOrDash(simResult.simulated_score.current_score_display)}{" "}
                          <span className="text-xs font-normal text-blue-800">
                            ({simResult.simulated_score.current_grade ?? "—"})
                          </span>
                        </p>
                      </div>
                    </div>
                  )}
                </>
              )}
            </section>
          )}

          {/* Drilldown */}
          <section className="rounded-lg border border-slate-200 bg-white p-4 shadow-xs">
            <h2 className="text-sm font-semibold text-slate-900">
              Audit Drilldown ({drilldown.length})
            </h2>
            {drilldown.length === 0 ? (
              <p className="mt-2 text-xs text-slate-500">No scored audits in this filter cohort.</p>
            ) : (
              <div
                tabIndex={0}
                role="region"
                aria-label="Underlying scored audits table"
                className="mt-3 overflow-x-auto rounded focus:outline-none focus:ring-2 focus:ring-blue-500"
              >
                <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                  <caption className="sr-only">Underlying scored audits for analytics cohort</caption>
                  <thead className="bg-slate-50 font-semibold text-slate-600">
                    <tr>
                      <th scope="col" className="px-3 py-2">Audit</th>
                      <th scope="col" className="px-3 py-2">Outlet</th>
                      <th scope="col" className="px-3 py-2">Checklist</th>
                      <th scope="col" className="px-3 py-2">Status</th>
                      <th scope="col" className="px-3 py-2 text-right">Original</th>
                      <th scope="col" className="px-3 py-2 text-right">Current</th>
                      <th scope="col" className="px-3 py-2">Approved (IST)</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200">
                    {drilldown.map((row) => {
                      const href =
                        account.role === "ADMIN"
                          ? `/admin/audits/${encodeURIComponent(row.audit_id)}`
                          : account.role === "AUDITOR"
                            ? `/auditor/audits/${encodeURIComponent(row.audit_id)}`
                            : `/dealer/audits/${encodeURIComponent(row.audit_id)}`;
                      return (
                        <tr key={row.audit_id}>
                          <td className="px-3 py-2 font-mono">
                            <Link href={href} className="text-blue-700 hover:underline">
                              {row.audit_id}
                            </Link>
                          </td>
                          <td className="px-3 py-2 font-mono whitespace-nowrap">{row.outlet_code}</td>
                          <td className="px-3 py-2 font-mono">{row.checklist_id} v{row.checklist_version}</td>
                          <td className="px-3 py-2"><AuditStatusBadge status={row.audit_status} /></td>
                          <td className="px-3 py-2 text-right font-mono tabular-nums">{formatScoreOrDash(row.original_score)}</td>
                          <td className="px-3 py-2 text-right font-mono tabular-nums font-semibold">{formatScoreOrDash(row.current_score)}</td>
                          <td className="px-3 py-2 font-mono tabular-nums text-slate-600">{formatIstDateTime(row.approved_at)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      )}
    </AppShell>
  );
}

export default function AnalyticsPage() {
  return (
    <Suspense
      fallback={
        <main className="mx-auto max-w-6xl px-4 py-10">
          <WorkspaceSkeleton label="Loading analytics workspace" />
        </main>
      }
    >
      <AnalyticsContent />
    </Suspense>
  );
}
