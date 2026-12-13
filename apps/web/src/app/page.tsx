import Link from "next/link";
import { ArrowRight, Camera, ClipboardText } from "@phosphor-icons/react/dist/ssr";
import { ApiStatusPanel } from "@/components/ApiStatusPanel";

export default function HomePage() {
  return (
    <main className="mx-auto max-w-6xl space-y-8 px-4 py-8 sm:px-6 sm:py-10">
      <section aria-labelledby="foundation-heading" className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="rounded-md border border-slate-200 bg-white px-2.5 py-0.5 text-xs font-medium text-slate-700">
            Batch 1 Pilot · rule_counter_unobstructed
          </span>
        </div>
        <h1
          id="foundation-heading"
          className="text-2xl font-semibold tracking-tight text-slate-900 sm:text-3xl"
        >
          Visual compliance auditing platform
        </h1>
        <p className="max-w-[65ch] text-base leading-relaxed text-slate-600">
          Auditra AI guides retail outlet audits from evidence capture through
          advisory vision inspection and human auditor review. Start in Dealer
          Submission or open Auditor Review in a separate browser tab, and verify
          API connectivity below.
        </p>

        <div className="grid grid-cols-1 gap-4 pt-2 sm:grid-cols-2">
          <Link
            href="/dealer"
            className="group flex items-start justify-between gap-4 rounded-lg border border-slate-200 bg-white p-5 shadow-xs transition-colors hover:border-blue-300 hover:bg-blue-50/30 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
          >
            <div className="space-y-1.5">
              <div className="inline-flex items-center gap-2 text-sm font-semibold text-slate-900">
                <Camera
                  size={18}
                  weight="bold"
                  className="text-blue-600"
                  aria-hidden="true"
                />
                <span>Dealer Submission</span>
              </div>
              <p className="text-sm leading-relaxed text-slate-600">
                Inspect framing instructions and upload the checkout counter
                photograph for{" "}
                <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-800">
                  aud_2026_12_voltra_s17
                </code>
                .
              </p>
            </div>
            <ArrowRight
              size={18}
              weight="bold"
              aria-hidden="true"
              className="mt-0.5 shrink-0 text-slate-400 transition-transform group-hover:translate-x-0.5 group-hover:text-blue-600"
            />
          </Link>

          <Link
            href="/auditor"
            className="group flex items-start justify-between gap-4 rounded-lg border border-slate-200 bg-white p-5 shadow-xs transition-colors hover:border-blue-300 hover:bg-blue-50/30 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
          >
            <div className="space-y-1.5">
              <div className="inline-flex items-center gap-2 text-sm font-semibold text-slate-900">
                <ClipboardText
                  size={18}
                  weight="bold"
                  className="text-blue-600"
                  aria-hidden="true"
                />
                <span>Auditor Review</span>
              </div>
              <p className="text-sm leading-relaxed text-slate-600">
                Retrieve the private evidence photograph independently from the
                backend and review advisory AI findings.
              </p>
            </div>
            <ArrowRight
              size={18}
              weight="bold"
              aria-hidden="true"
              className="mt-0.5 shrink-0 text-slate-400 transition-transform group-hover:translate-x-0.5 group-hover:text-blue-600"
            />
          </Link>
        </div>
      </section>

      <ApiStatusPanel />
    </main>
  );
}
