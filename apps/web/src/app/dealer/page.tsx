import type { Metadata } from "next";
import { DealerSubmissionClient } from "@/components/DealerSubmissionClient";

export const metadata: Metadata = {
  title: "Dealer Submission | Auditra AI",
  description:
    "Submit a checkout counter evidence photograph for Batch 1 audit aud_2026_12_voltra_s17.",
};

export default function DealerPage() {
  return (
    <main className="mx-auto max-w-6xl space-y-6 px-4 py-8 sm:px-6 sm:py-10">
      <section aria-labelledby="dealer-heading" className="space-y-1.5">
        <h1
          id="dealer-heading"
          className="text-2xl font-semibold tracking-tight text-slate-900 sm:text-3xl"
        >
          Dealer Evidence Submission
        </h1>
        <p className="max-w-[65ch] text-sm leading-relaxed text-slate-600 sm:text-base">
          Review the rule requirements below and submit a single unobstructed
          checkout counter photograph for advisory compliance inspection.
        </p>
      </section>

      <DealerSubmissionClient />
    </main>
  );
}
