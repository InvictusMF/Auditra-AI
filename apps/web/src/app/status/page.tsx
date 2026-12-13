import type { Metadata } from "next";
import { ApiStatusPanel } from "@/components/ApiStatusPanel";

export const metadata: Metadata = {
  title: "System Status | Auditra AI",
  description:
    "Runtime API connectivity and PostgreSQL readiness verification for Auditra AI.",
};

export default function StatusPage() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 px-4 py-8 sm:px-6 sm:py-10">
      <section aria-labelledby="status-heading" className="space-y-2">
        <h1
          id="status-heading"
          className="text-2xl font-semibold tracking-tight text-slate-900 sm:text-3xl"
        >
          System Status
        </h1>
        <p className="max-w-[65ch] text-sm leading-relaxed text-slate-600 sm:text-base">
          Verify live connectivity to the FastAPI backend and PostgreSQL database
          before running Batch 1 dealer uploads or auditor reviews.
        </p>
      </section>

      <ApiStatusPanel />
    </main>
  );
}
