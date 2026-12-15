"use client";

import Link from "next/link";
import { ShieldWarning } from "@phosphor-icons/react";
import { getRoleHomePath, useAuth } from "@/lib/auth-context";
import { RoleBadge } from "@/components/ui/StatusBadge";

export default function UnauthorizedPage() {
  const { status, account, logout } = useAuth();

  return (
    <main className="flex min-h-[100dvh] items-center justify-center bg-[var(--surface-page)] px-4 py-10">
      <section className="w-full max-w-md space-y-5 rounded-lg border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
        <div className="flex items-start gap-3">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-md border border-rose-200 bg-rose-50 text-rose-700">
            <ShieldWarning size={22} weight="bold" aria-hidden="true" />
          </span>
          <div className="space-y-1">
            <h1 className="text-lg font-semibold text-slate-900">
              Access denied for this role
            </h1>
            <p className="text-sm leading-relaxed text-slate-600">
              Your account does not have permission to open that workspace or
              resource.
            </p>
          </div>
        </div>

        {status === "authenticated" && account && (
          <div className="flex items-center justify-between rounded-md border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs">
            <span className="truncate font-medium text-slate-700">
              Signed in as {account.email}
            </span>
            <RoleBadge role={account.role} />
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2.5">
          <Link
            href={account ? getRoleHomePath(account.role) : "/login"}
            className="inline-flex min-h-[40px] items-center rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
          >
            {account ? "Go to my workspace" : "Go to Sign in"}
          </Link>
          {account && (
            <button
              type="button"
              onClick={() => void logout()}
              className="inline-flex min-h-[40px] items-center rounded-md border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Sign out
            </button>
          )}
        </div>
      </section>
    </main>
  );
}
