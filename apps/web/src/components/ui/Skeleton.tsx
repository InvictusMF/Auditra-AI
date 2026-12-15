export function SkeletonBlock({ className = "h-4 w-full" }: { className?: string }) {
  return (
    <div
      aria-hidden="true"
      className={`animate-pulse rounded bg-slate-200/80 ${className}`}
    />
  );
}

export function TableSkeleton({
  rows = 5,
  label = "Loading records",
}: {
  rows?: number;
  label?: string;
}) {
  return (
    <div
      aria-busy="true"
      aria-label={label}
      className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs"
    >
      <div className="mb-4 flex items-center justify-between gap-4">
        <SkeletonBlock className="h-5 w-40" />
        <SkeletonBlock className="h-9 w-28" />
      </div>
      <div className="space-y-3">
        {Array.from({ length: rows }).map((_, idx) => (
          <div key={idx} className="grid grid-cols-4 gap-3 border-t border-slate-100 pt-3">
            <SkeletonBlock className="h-4 w-full" />
            <SkeletonBlock className="h-4 w-4/5" />
            <SkeletonBlock className="h-4 w-3/5" />
            <SkeletonBlock className="h-4 w-2/3" />
          </div>
        ))}
      </div>
    </div>
  );
}

export function WorkspaceSkeleton({ label = "Loading workspace" }: { label?: string }) {
  return (
    <div aria-busy="true" aria-label={label} className="space-y-6">
      <div className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
        <SkeletonBlock className="h-6 w-56" />
        <SkeletonBlock className="mt-2 h-4 w-80 max-w-full" />
      </div>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {Array.from({ length: 4 }).map((_, i) => (
          <div
            key={i}
            className="rounded-lg border border-slate-200 bg-white p-4 shadow-xs"
          >
            <SkeletonBlock className="h-3.5 w-24" />
            <SkeletonBlock className="mt-2 h-7 w-16" />
          </div>
        ))}
      </div>
      <TableSkeleton rows={4} label={label} />
    </div>
  );
}
