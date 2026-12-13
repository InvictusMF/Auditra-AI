import type { Metadata } from "next";
import { AuditorReviewClient } from "@/components/AuditorReviewClient";

export const metadata: Metadata = {
  title: "Auditor Review | Auditra AI",
  description:
    "Review privately retrieved counter evidence and advisory AI findings for Batch 1 audit aud_2026_12_voltra_s17.",
};

export default function AuditorPage() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 px-4 py-8 sm:px-6 sm:py-10">
      <section aria-labelledby="auditor-heading" className="space-y-1.5">
        <h1
          id="auditor-heading"
          className="text-2xl font-semibold tracking-tight text-slate-900 sm:text-3xl"
        >
          Auditor Evidence Review
        </h1>
        <p className="max-w-[65ch] text-sm leading-relaxed text-slate-600 sm:text-base">
          Inspect the privately retrieved counter photograph and review the
          backend analysis status. AI proposals are advisory only and require
          human auditor judgment.
        </p>
      </section>

      <AuditorReviewClient />
    </main>
  );
}
