"use client";

import Link from "next/link";
import { ShieldCheck } from "@phosphor-icons/react";
import { ApiStatusPanel } from "@/components/ApiStatusPanel";
import { AppShell } from "@/components/shell/AppShell";
import { useAuth } from "@/lib/auth-context";

export default function StatusPage() {
  const { status, account } = useAuth();

  if (status === "authenticated" && account) {
    return (
      <AppShell
        title="System Status"
        subtitle="Verify live connectivity to the backend API and PostgreSQL readiness."
        breadcrumbs={[{ label: "System Status" }]}
      >
        <ApiStatusPanel />
      </AppShell>
    );
  }

  return (
    <div className="min-h-[100dvh] bg-[var(--surface-page)]">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex h-16 max-w-5xl items-center justify-between px-4 sm:px-6">
          <Link href="/login" className="inline-flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-md bg-blue-600 text-white">
              <ShieldCheck size={18} weight="bold" aria-hidden="true" />
            </span>
            <span className="text-base font-semibold tracking-tight text-slate-900">
              Auditra AI
            </span>
          </Link>
          <Link
            href="/login"
            className="inline-flex min-h-[40px] items-center rounded-md bg-blue-600 px-3.5 py-2 text-sm font-medium text-white hover:bg-blue-700"
          >
            Sign in
          </Link>
        </div>
      </header>

      <main className="mx-auto max-w-5xl space-y-6 px-4 py-8 sm:px-6">
        <div className="space-y-1.5">
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
            System Status
          </h1>
          <p className="max-w-[65ch] text-sm leading-relaxed text-slate-600 sm:text-base">
            Public runtime diagnostics for API connectivity and PostgreSQL
            readiness. Available even while authentication is offline.
          </p>
        </div>

        <ApiStatusPanel />
      </main>
    </div>
  );
}
