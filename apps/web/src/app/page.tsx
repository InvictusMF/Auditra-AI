import { ApiStatusPanel } from "@/components/ApiStatusPanel";

export default function HomePage() {
  return (
    <div className="min-h-[100dvh] bg-[var(--surface-page)] text-[var(--ink-primary)]">
      <header className="border-b border-zinc-200 bg-white">
        <div className="mx-auto flex max-w-4xl flex-wrap items-center justify-between gap-3 px-4 py-4 sm:px-6">
          <div className="flex items-center gap-3">
            <span className="text-lg font-semibold tracking-tight text-zinc-900">
              Auditra AI
            </span>
            <span className="rounded-md border border-zinc-200 bg-zinc-100 px-2.5 py-0.5 text-xs font-medium text-zinc-700">
              Current milestone: Foundation
            </span>
          </div>
          <span className="font-mono text-xs text-zinc-600">
            apps/web
          </span>
        </div>
      </header>

      <main className="mx-auto max-w-4xl space-y-8 px-4 py-10 sm:px-6 sm:py-12">
        <section aria-labelledby="foundation-heading" className="space-y-3">
          <h1
            id="foundation-heading"
            className="text-2xl font-semibold tracking-tight text-zinc-900 sm:text-3xl"
          >
            Visual compliance auditing platform
          </h1>
          <p className="max-w-[65ch] text-base leading-relaxed text-zinc-600">
            Auditra AI guides retail outlet audits from evidence capture through
            AI-assisted inspection and auditor sign-off. This foundation surface
            verifies live frontend-to-API connectivity and PostgreSQL readiness
            before Batch 1 screens are added.
          </p>
        </section>

        <ApiStatusPanel />

        <section
          aria-labelledby="next-milestone-heading"
          className="rounded-lg border border-zinc-200 bg-white p-5"
        >
          <h2
            id="next-milestone-heading"
            className="text-base font-semibold text-zinc-900"
          >
            Planned Batch 1 scope (not yet active)
          </h2>
          <p className="mt-1.5 max-w-[65ch] text-sm leading-relaxed text-zinc-600">
            Batch 1 will connect the dealer upload screen, private evidence
            persistence, and Gemini vision analysis around the{" "}
            <code className="rounded bg-zinc-100 px-1.5 py-0.5 font-mono text-xs text-zinc-800">
              rule_counter_unobstructed
            </code>{" "}
            checklist rule. Shared payload examples live in{" "}
            <code className="rounded bg-zinc-100 px-1.5 py-0.5 font-mono text-xs text-zinc-800">
              contracts/batch-1/
            </code>
            .
          </p>
        </section>
      </main>
    </div>
  );
}
