import { FolderOpen } from "@phosphor-icons/react";

interface EmptyStateProps {
  title: string;
  description: string;
  icon?: React.ReactNode;
  action?: React.ReactNode;
}

export function EmptyState({
  title,
  description,
  icon,
  action,
}: EmptyStateProps) {
  return (
    <div className="rounded-lg border border-dashed border-slate-300 bg-white px-6 py-10 text-center">
      <div className="mx-auto flex max-w-md flex-col items-center gap-3">
        <span className="flex h-11 w-11 items-center justify-center rounded-full border border-slate-200 bg-slate-50 text-slate-600">
          {icon ?? <FolderOpen size={22} weight="bold" aria-hidden="true" />}
        </span>
        <div className="space-y-1">
          <h2 className="text-base font-semibold text-slate-900">{title}</h2>
          <p className="text-sm leading-relaxed text-slate-600">{description}</p>
        </div>
        {action && <div className="pt-1">{action}</div>}
      </div>
    </div>
  );
}
