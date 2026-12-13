"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Camera,
  ClipboardText,
  Pulse,
  ShieldCheck,
} from "@phosphor-icons/react";

interface NavDestination {
  href: string;
  label: string;
  matchPaths: readonly string[];
  icon: "dealer" | "auditor" | "status";
}

const NAV_DESTINATIONS: readonly NavDestination[] = [
  {
    href: "/dealer",
    label: "Dealer Submission",
    matchPaths: ["/dealer"],
    icon: "dealer",
  },
  {
    href: "/auditor",
    label: "Auditor Review",
    matchPaths: ["/auditor"],
    icon: "auditor",
  },
  {
    href: "/status",
    label: "System Status",
    matchPaths: ["/status", "/"],
    icon: "status",
  },
];

function NavIcon({ kind }: { kind: NavDestination["icon"] }) {
  if (kind === "dealer") {
    return <Camera size={16} weight="bold" aria-hidden="true" />;
  }
  if (kind === "auditor") {
    return <ClipboardText size={16} weight="bold" aria-hidden="true" />;
  }
  return <Pulse size={16} weight="bold" aria-hidden="true" />;
}

export function AppHeader() {
  const pathname = usePathname();

  return (
    <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur-xs">
      <div className="mx-auto flex max-w-6xl flex-col gap-3 px-4 py-3 sm:px-6 md:flex-row md:items-center md:justify-between">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Link
            href="/"
            className="inline-flex items-center gap-2.5 rounded-md py-1 pr-2 text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
          >
            <span className="flex h-8 w-8 items-center justify-center rounded-md bg-blue-600 text-white shadow-xs">
              <ShieldCheck size={18} weight="bold" aria-hidden="true" />
            </span>
            <span className="text-base font-semibold tracking-tight text-slate-900">
              Auditra AI
            </span>
          </Link>

          <span
            className="rounded-md border border-slate-200 bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700"
            title="Batch 1 demonstration views without login or role-based access enforcement"
          >
            Batch 1 · Demo Views
          </span>
        </div>

        <nav
          aria-label="Primary navigation"
          className="flex flex-wrap items-center gap-1.5"
        >
          {NAV_DESTINATIONS.map((item) => {
            const isActive = item.matchPaths.includes(pathname);
            return (
              <Link
                key={item.href}
                href={item.href}
                aria-current={isActive ? "page" : undefined}
                className={`inline-flex min-h-[38px] items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 ${
                  isActive
                    ? "border-blue-200 bg-blue-50 text-blue-700"
                    : "border-transparent text-slate-600 hover:border-slate-200 hover:bg-slate-50 hover:text-slate-900"
                }`}
              >
                <NavIcon kind={item.icon} />
                <span>{item.label}</span>
              </Link>
            );
          })}
        </nav>
      </div>
    </header>
  );
}
