import {
  BATCH_1_REQUIRED_PHOTO_INSTRUCTION,
  type AssignedAudit,
  type AuditRule,
} from "@/lib/audit-types";

interface AuditSummaryProps {
  audit: AssignedAudit;
  rule: AuditRule;
}

function formatDueDate(isoString: string): string {
  const parsed = new Date(isoString);
  if (Number.isNaN(parsed.getTime())) {
    return isoString;
  }
  return new Intl.DateTimeFormat("en-US", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "UTC",
  }).format(parsed) + " UTC";
}

export function AuditSummary({ audit, rule }: AuditSummaryProps) {
  return (
    <section
      aria-labelledby="audit-summary-heading"
      className="rounded-lg border border-slate-200 bg-white shadow-xs"
    >
      <div className="flex flex-col gap-3 border-b border-slate-200 px-5 py-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2
              id="audit-summary-heading"
              className="text-base font-semibold text-slate-900"
            >
              {audit.outlet.name}
            </h2>
            {audit.outlet.city && (
              <span className="rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-600">
                {audit.outlet.city}
              </span>
            )}
          </div>
          <p className="text-sm text-slate-600">
            {audit.company.name} · Checklist{" "}
            <span className="font-mono text-xs text-slate-700">
              {audit.checklist.checklist_id} v{audit.checklist.version}
            </span>
          </p>
        </div>

        <span className="inline-flex w-fit items-center rounded-md border border-slate-200 bg-slate-100 px-2.5 py-1 text-xs font-medium capitalize text-slate-700">
          Audit status: {audit.status}
        </span>
      </div>

      <dl className="grid grid-cols-1 gap-4 border-b border-slate-200 px-5 py-4 text-sm sm:grid-cols-2 lg:grid-cols-4">
        <div className="space-y-0.5">
          <dt className="text-xs font-medium text-slate-500">Audit ID</dt>
          <dd className="break-all font-mono text-xs text-slate-800">
            {audit.audit_id}
          </dd>
        </div>
        <div className="space-y-0.5">
          <dt className="text-xs font-medium text-slate-500">Outlet ID</dt>
          <dd className="break-all font-mono text-xs text-slate-800">
            {audit.outlet.outlet_id}
          </dd>
        </div>
        <div className="space-y-0.5">
          <dt className="text-xs font-medium text-slate-500">Assigned Auditor</dt>
          <dd className="text-sm font-medium text-slate-800">
            {audit.assigned_auditor.display_name}
          </dd>
        </div>
        <div className="space-y-0.5">
          <dt className="text-xs font-medium text-slate-500">Due Date</dt>
          <dd className="font-mono text-xs text-slate-800 tabular-nums">
            {formatDueDate(audit.due_at)}
          </dd>
        </div>
      </dl>

      <div className="space-y-2 px-5 py-4">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="text-sm font-semibold text-slate-900">
            Rule: {rule.title}
          </h3>
          <code className="break-all rounded bg-slate-100 px-2 py-0.5 font-mono text-xs text-slate-700">
            {rule.rule_id}
          </code>
        </div>
        <p className="max-w-[75ch] text-sm leading-relaxed text-slate-600">
          {rule.criterion}
        </p>
        <p className="text-sm text-slate-700">
          <span className="font-medium text-slate-900">Required view: </span>
          {rule.required_view || BATCH_1_REQUIRED_PHOTO_INSTRUCTION}
        </p>
      </div>
    </section>
  );
}
