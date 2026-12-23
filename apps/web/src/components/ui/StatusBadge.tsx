import {
  Archive,
  CheckCircle,
  Clock,
  Eye,
  FileText,
  Hourglass,
  Lock,
  PaperPlaneTilt,
  Prohibit,
  ShieldCheck,
  Storefront,
  UserCheck,
  Warning,
  XCircle,
} from "@phosphor-icons/react";
import type {
  AccountRole,
  AccountStatus,
  AuditStatus,
  ChecklistStatus,
  FinalOutcome,
  OutletStatus,
  RuleSeverity,
} from "@/lib/contracts-b2";

import type {
  CorrectiveTaskStatus,
  NotificationPriority,
  VerificationMode,
} from "@/lib/contracts-b3";

type BadgeTone =
  | "neutral"
  | "info"
  | "success"
  | "warning"
  | "danger"
  | "accent";

const TONE_CLASSES: Record<BadgeTone, string> = {
  neutral: "border-slate-300 bg-slate-100 text-slate-800",
  info: "border-blue-200 bg-blue-50 text-blue-800",
  accent: "border-indigo-200 bg-indigo-50 text-indigo-800",
  success: "border-emerald-200 bg-emerald-50 text-emerald-800",
  warning: "border-amber-200 bg-amber-50 text-amber-900",
  danger: "border-rose-200 bg-rose-50 text-rose-800",
};

export function StatusBadge({
  tone,
  label,
  icon,
  className = "",
}: {
  tone: BadgeTone;
  label: string;
  icon?: React.ReactNode;
  className?: string;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-md border px-2 py-0.5 text-xs font-medium ${TONE_CLASSES[tone]} ${className}`}
    >
      {icon}
      <span>{label}</span>
    </span>
  );
}

const AUDIT_STATUS_META: Record<
  AuditStatus,
  { label: string; tone: BadgeTone }
> = {
  assigned: { label: "Assigned", tone: "neutral" },
  in_progress: { label: "In Progress", tone: "info" },
  submitted: { label: "Submitted", tone: "accent" },
  in_review: { label: "In Review", tone: "info" },
  retake_requested: { label: "Retake Requested", tone: "warning" },
  resubmitted: { label: "Resubmitted", tone: "accent" },
  review_completed: { label: "Review Completed (Legacy)", tone: "success" },
  correction_open: { label: "Correction Open", tone: "warning" },
  closed: { label: "Closed", tone: "success" },
  superseded: { label: "Superseded (T=0)", tone: "neutral" },
};

export function AuditStatusBadge({ status }: { status: AuditStatus | string }) {
  const meta =
    status in AUDIT_STATUS_META
      ? AUDIT_STATUS_META[status as AuditStatus]
      : { label: status, tone: "neutral" as BadgeTone };

  return (
    <StatusBadge
      tone={meta.tone}
      label={meta.label}
      icon={
        status === "review_completed" || status === "closed" ? (
          <CheckCircle size={13} weight="bold" aria-hidden="true" />
        ) : status === "retake_requested" || status === "correction_open" ? (
          <Warning size={13} weight="bold" aria-hidden="true" />
        ) : status === "superseded" ? (
          <Archive size={13} weight="bold" aria-hidden="true" />
        ) : status === "submitted" || status === "resubmitted" ? (
          <PaperPlaneTilt size={13} weight="bold" aria-hidden="true" />
        ) : status === "in_review" ? (
          <Eye size={13} weight="bold" aria-hidden="true" />
        ) : (
          <Clock size={13} weight="bold" aria-hidden="true" />
        )
      }
    />
  );
}

export function CorrectiveTaskStatusBadge({
  status,
}: {
  status: CorrectiveTaskStatus | string;
}) {
  const meta: Record<string, { label: string; tone: BadgeTone }> = {
    open: { label: "Open", tone: "warning" },
    in_progress: { label: "In Progress", tone: "info" },
    awaiting_verification: { label: "Awaiting Verification", tone: "accent" },
    resolved: { label: "Resolved", tone: "success" },
  };
  const cfg = meta[status] ?? { label: status, tone: "neutral" as BadgeTone };
  return (
    <StatusBadge
      tone={cfg.tone}
      label={cfg.label}
      icon={
        status === "resolved" ? (
          <CheckCircle size={13} weight="bold" aria-hidden="true" />
        ) : status === "awaiting_verification" ? (
          <Hourglass size={13} weight="bold" aria-hidden="true" />
        ) : (
          <Clock size={13} weight="bold" aria-hidden="true" />
        )
      }
    />
  );
}

export function VerificationModeBadge({
  mode,
}: {
  mode: VerificationMode | string | null | undefined;
}) {
  if (mode === "manual_only") {
    return (
      <StatusBadge
        tone="neutral"
        label="Manual Only"
        icon={<UserCheck size={13} weight="bold" aria-hidden="true" />}
      />
    );
  }
  if (mode === "mixed") {
    return <StatusBadge tone="info" label="Assisted (Mixed)" />;
  }
  return <StatusBadge tone="accent" label="Visual Assisted" />;
}

export function NotificationPriorityBadge({
  priority,
}: {
  priority: NotificationPriority | string;
}) {
  if (priority === "critical") {
    return <StatusBadge tone="danger" label="Critical" />;
  }
  if (priority === "high") {
    return <StatusBadge tone="warning" label="High" />;
  }
  if (priority === "low") {
    return <StatusBadge tone="neutral" label="Info" />;
  }
  return <StatusBadge tone="info" label="Normal" />;
}

export function OverdueBadge() {
  return (
    <StatusBadge
      tone="danger"
      label="Overdue"
      icon={<Warning size={13} weight="bold" aria-hidden="true" />}
    />
  );
}

export function RoleBadge({ role }: { role: AccountRole }) {
  const meta: Record<AccountRole, { label: string; tone: BadgeTone }> = {
    ADMIN: { label: "Admin", tone: "accent" },
    AUDITOR: { label: "Auditor", tone: "info" },
    DEALER: { label: "Dealer", tone: "neutral" },
  };
  const cfg = meta[role];
  return (
    <StatusBadge
      tone={cfg.tone}
      label={cfg.label}
      icon={
        role === "ADMIN" ? (
          <ShieldCheck size={13} weight="bold" aria-hidden="true" />
        ) : role === "AUDITOR" ? (
          <UserCheck size={13} weight="bold" aria-hidden="true" />
        ) : (
          <Storefront size={13} weight="bold" aria-hidden="true" />
        )
      }
    />
  );
}

export function AccountStatusBadge({ status }: { status: AccountStatus }) {
  if (status === "active") {
    return (
      <StatusBadge
        tone="success"
        label="Active"
        icon={<CheckCircle size={13} weight="bold" aria-hidden="true" />}
      />
    );
  }
  if (status === "pending_activation") {
    return (
      <StatusBadge
        tone="warning"
        label="Pending Activation"
        icon={<Hourglass size={13} weight="bold" aria-hidden="true" />}
      />
    );
  }
  return (
    <StatusBadge
      tone="danger"
      label="Disabled"
      icon={<Prohibit size={13} weight="bold" aria-hidden="true" />}
    />
  );
}

export function OutletStatusBadge({ status }: { status: OutletStatus }) {
  return status === "active" ? (
    <StatusBadge
      tone="success"
      label="Active"
      icon={<CheckCircle size={13} weight="bold" aria-hidden="true" />}
    />
  ) : (
    <StatusBadge
      tone="neutral"
      label="Archived"
      icon={<Archive size={13} weight="bold" aria-hidden="true" />}
    />
  );
}

export function ChecklistStatusBadge({ status }: { status: ChecklistStatus }) {
  return status === "published" ? (
    <StatusBadge
      tone="success"
      label="Published (Immutable)"
      icon={<Lock size={13} weight="bold" aria-hidden="true" />}
    />
  ) : (
    <StatusBadge
      tone="warning"
      label="Draft"
      icon={<FileText size={13} weight="bold" aria-hidden="true" />}
    />
  );
}

export function SeverityBadge({ severity }: { severity: RuleSeverity }) {
  if (severity === "critical") {
    return <StatusBadge tone="danger" label="Critical" />;
  }
  if (severity === "major") {
    return <StatusBadge tone="warning" label="Major" />;
  }
  return <StatusBadge tone="neutral" label="Minor" />;
}

export function FinalOutcomeBadge({
  outcome,
}: {
  outcome: FinalOutcome | null;
}) {
  if (outcome === "pass") {
    return (
      <StatusBadge
        tone="success"
        label="Pass"
        icon={<CheckCircle size={13} weight="bold" aria-hidden="true" />}
      />
    );
  }
  if (outcome === "fail") {
    return (
      <StatusBadge
        tone="danger"
        label="Fail"
        icon={<XCircle size={13} weight="bold" aria-hidden="true" />}
      />
    );
  }
  if (outcome === "not_applicable") {
    return (
      <StatusBadge
        tone="neutral"
        label="Not Applicable"
        icon={<Prohibit size={13} weight="bold" aria-hidden="true" />}
      />
    );
  }
  return (
    <StatusBadge
      tone="warning"
      label="Pending Decision"
      icon={<Clock size={13} weight="bold" aria-hidden="true" />}
    />
  );
}
