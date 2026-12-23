"use client";

import { Fragment, useEffect, useId, useRef, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Bell,
  Camera,
  CaretDown,
  CaretRight,
  ChartBar,
  CheckSquareOffset,
  ClipboardText,
  FilePdf,
  Gauge,
  Key,
  List,
  ListChecks,
  Pulse,
  ShieldCheck,
  SignOut,
  Storefront,
  UploadSimple,
  Users,
  X,
} from "@phosphor-icons/react";
import { getUnreadNotificationCount } from "@/lib/api-b3";
import { useAuth } from "@/lib/auth-context";
import type { AccountRole } from "@/lib/contracts-b2";
import { RoleBadge } from "@/components/ui/StatusBadge";

export interface BreadcrumbItem {
  label: string;
  href?: string;
}

interface NavItem {
  href: string;
  label: string;
  icon:
    | "overview"
    | "accounts"
    | "outlets"
    | "checklists"
    | "import"
    | "audits"
    | "dealer"
    | "auditor"
    | "tasks"
    | "analytics"
    | "notifications"
    | "reports"
    | "status";
  exact?: boolean;
}

const ROLE_NAV_ITEMS: Record<AccountRole, readonly NavItem[]> = {
  ADMIN: [
    { href: "/admin", label: "Overview", icon: "overview", exact: true },
    { href: "/admin/accounts", label: "Accounts", icon: "accounts" },
    { href: "/admin/outlets", label: "Outlets", icon: "outlets" },
    { href: "/admin/checklists", label: "Checklists", icon: "checklists", exact: false },
    { href: "/admin/checklists/import", label: "Import Template", icon: "import", exact: true },
    { href: "/admin/audits", label: "Audits", icon: "audits" },
    { href: "/tasks", label: "Corrective Tasks", icon: "tasks" },
    { href: "/analytics", label: "Analytics", icon: "analytics" },
    { href: "/reports", label: "Reports", icon: "reports" },
    { href: "/notifications", label: "Alerts", icon: "notifications" },
    { href: "/status", label: "System Status", icon: "status", exact: true },
  ],
  DEALER: [
    { href: "/dealer", label: "My Audits", icon: "dealer" },
    { href: "/tasks", label: "My Tasks", icon: "tasks" },
    { href: "/analytics", label: "My Analytics", icon: "analytics" },
    { href: "/reports", label: "Reports", icon: "reports" },
    { href: "/notifications", label: "Alerts", icon: "notifications" },
    { href: "/status", label: "System Status", icon: "status", exact: true },
  ],
  AUDITOR: [
    { href: "/auditor", label: "Assigned Reviews", icon: "auditor" },
    { href: "/tasks", label: "Verify Proofs", icon: "tasks" },
    { href: "/analytics", label: "Analytics", icon: "analytics" },
    { href: "/reports", label: "Reports", icon: "reports" },
    { href: "/notifications", label: "Alerts", icon: "notifications" },
    { href: "/status", label: "System Status", icon: "status", exact: true },
  ],
};

function NavGlyph({ kind }: { kind: NavItem["icon"] }) {
  switch (kind) {
    case "overview":
      return <Gauge size={17} weight="bold" aria-hidden="true" />;
    case "accounts":
      return <Users size={17} weight="bold" aria-hidden="true" />;
    case "outlets":
      return <Storefront size={17} weight="bold" aria-hidden="true" />;
    case "checklists":
      return <ListChecks size={17} weight="bold" aria-hidden="true" />;
    case "import":
      return <UploadSimple size={17} weight="bold" aria-hidden="true" />;
    case "audits":
      return <ClipboardText size={17} weight="bold" aria-hidden="true" />;
    case "dealer":
      return <Camera size={17} weight="bold" aria-hidden="true" />;
    case "auditor":
      return <ClipboardText size={17} weight="bold" aria-hidden="true" />;
    case "tasks":
      return <CheckSquareOffset size={17} weight="bold" aria-hidden="true" />;
    case "analytics":
      return <ChartBar size={17} weight="bold" aria-hidden="true" />;
    case "notifications":
      return <Bell size={17} weight="bold" aria-hidden="true" />;
    case "reports":
      return <FilePdf size={17} weight="bold" aria-hidden="true" />;
    case "status":
      return <Pulse size={17} weight="bold" aria-hidden="true" />;
  }
}

function isNavActive(pathname: string, item: NavItem): boolean {
  if (item.exact) {
    return pathname === item.href;
  }
  if (item.href === "/admin/checklists" && pathname.startsWith("/admin/checklists/import")) {
    return false;
  }
  return pathname === item.href || pathname.startsWith(`${item.href}/`);
}

export function AppShell({
  title,
  subtitle,
  breadcrumbs,
  actions,
  children,
}: {
  title: string;
  subtitle?: string;
  breadcrumbs?: readonly BreadcrumbItem[];
  actions?: React.ReactNode;
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  const { account, logout } = useAuth();

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [profileMenuOpen, setProfileMenuOpen] = useState(false);
  const [logoutError, setLogoutError] = useState<string | null>(null);
  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const [unreadCount, setUnreadCount] = useState<number>(0);

  const menuButtonRef = useRef<HTMLButtonElement | null>(null);
  const drawerCloseRef = useRef<HTMLButtonElement | null>(null);
  const drawerRef = useRef<HTMLDivElement | null>(null);
  const profileContainerRef = useRef<HTMLDivElement | null>(null);
  const drawerTitleId = useId();
  const profileMenuId = useId();

  useEffect(() => {
    setDrawerOpen(false);
    setProfileMenuOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (!account) {
      setUnreadCount(0);
      return;
    }
    const controller = new AbortController();
    let stopped = false;
    void getUnreadNotificationCount({ signal: controller.signal }).then((res) => {
      if (stopped || controller.signal.aborted) {
        return;
      }
      if (res.kind === "ok") {
        setUnreadCount(res.payload.unread_count);
      } else if (
        res.kind === "http_error" &&
        (res.httpStatus === 401 || res.httpStatus === 403 || res.httpStatus === 404)
      ) {
        stopped = true;
        setUnreadCount(0);
      }
    });
    return () => {
      stopped = true;
      controller.abort();
    };
  }, [account, pathname]);

  useEffect(() => {
    if (!drawerOpen) {
      return;
    }
    const menuBtn = menuButtonRef.current;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const timer = window.setTimeout(() => {
      drawerCloseRef.current?.focus();
    }, 0);

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setDrawerOpen(false);
        return;
      }
      if (event.key === "Tab" && drawerRef.current) {
        const focusables = Array.from(
          drawerRef.current.querySelectorAll<HTMLElement>(
            'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])',
          ),
        );
        if (focusables.length === 0) {
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = prevOverflow;
      menuBtn?.focus();
    };
  }, [drawerOpen]);

  useEffect(() => {
    if (!profileMenuOpen) {
      return;
    }
    const onPointerDown = (event: MouseEvent) => {
      if (
        profileContainerRef.current &&
        !profileContainerRef.current.contains(event.target as Node)
      ) {
        setProfileMenuOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setProfileMenuOpen(false);
      }
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [profileMenuOpen]);

  const handleLogout = async () => {
    if (isLoggingOut) {
      return;
    }
    setIsLoggingOut(true);
    setLogoutError(null);
    const res = await logout();
    if (!res.ok) {
      setLogoutError(res.error ?? "Unable to sign out right now.");
      setIsLoggingOut(false);
    }
  };

  const navItems: readonly NavItem[] = account
    ? ROLE_NAV_ITEMS[account.role]
    : [{ href: "/status", label: "System Status", icon: "status", exact: true }];

  const renderNavLinks = (onNavigate?: () => void) => (
    <nav aria-label="Workspace navigation" className="flex flex-col gap-1">
      {navItems.map((item) => {
        const active = isNavActive(pathname, item);
        return (
          <Link
            key={item.href}
            href={item.href}
            onClick={onNavigate}
            aria-current={active ? "page" : undefined}
            className={`inline-flex min-h-[42px] items-center gap-2.5 rounded-md border px-3 py-2 text-sm font-medium transition-colors ${
              active
                ? "border-blue-200 bg-blue-50 text-blue-700"
                : "border-transparent text-slate-700 hover:border-slate-200 hover:bg-slate-100 hover:text-slate-900"
            }`}
          >
            <NavGlyph kind={item.icon} />
            <span className="flex-1 truncate">{item.label}</span>
            {item.icon === "notifications" && unreadCount > 0 && (
              <span
                aria-label={`${unreadCount} unread alerts`}
                className="inline-flex min-w-[20px] items-center justify-center rounded-full bg-blue-600 px-1.5 py-0.5 font-mono text-[11px] font-semibold leading-none tabular-nums text-white"
              >
                {unreadCount > 99 ? "99+" : unreadCount}
              </span>
            )}
          </Link>
        );
      })}
    </nav>
  );

  return (
    <div className="min-h-[100dvh] bg-[var(--surface-page)] text-[var(--ink-primary)] lg:flex">
      {/* Desktop sidebar */}
      <aside className="hidden w-64 shrink-0 flex-col border-r border-slate-200 bg-white lg:flex">
        <div className="flex h-16 items-center gap-2.5 border-b border-slate-200 px-5">
          <Link
            href={account ? navItems[0]?.href ?? "/" : "/"}
            className="inline-flex items-center gap-2.5 rounded-md py-1"
          >
            <span className="flex h-8 w-8 items-center justify-center rounded-md bg-blue-600 text-white shadow-xs">
              <ShieldCheck size={18} weight="bold" aria-hidden="true" />
            </span>
            <span className="text-base font-semibold tracking-tight text-slate-900">
              Auditra AI
            </span>
          </Link>
        </div>

        <div className="flex-1 overflow-y-auto px-3 py-4">
          {renderNavLinks()}
        </div>

        {account && (
          <div className="border-t border-slate-200 p-4">
            <div className="space-y-1">
              <div className="flex items-center justify-between gap-2">
                <p className="truncate text-sm font-semibold text-slate-900">
                  {account.full_name}
                </p>
                <RoleBadge role={account.role} />
              </div>
              <p className="truncate text-xs text-slate-600">{account.email}</p>
            </div>
            <div className="mt-3 flex flex-col gap-1">
              <Link
                href="/settings/security"
                className="inline-flex min-h-[38px] items-center gap-2 rounded-md px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 hover:text-slate-900"
              >
                <Key size={15} weight="bold" aria-hidden="true" />
                <span>Security Settings</span>
              </Link>
              <button
                type="button"
                disabled={isLoggingOut}
                onClick={() => void handleLogout()}
                className="inline-flex min-h-[38px] items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-xs font-medium text-rose-700 hover:bg-rose-50 disabled:opacity-60"
              >
                <SignOut size={15} weight="bold" aria-hidden="true" />
                <span>{isLoggingOut ? "Signing out..." : "Sign out"}</span>
              </button>
            </div>
          </div>
        )}
      </aside>

      {/* Mobile slide-over drawer */}
      {drawerOpen && (
        <div
          className="fixed inset-0 z-50 flex lg:hidden"
          onClick={() => setDrawerOpen(false)}
        >
          <div className="fixed inset-0 bg-slate-950/50" aria-hidden="true" />
          <div
            ref={drawerRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby={drawerTitleId}
            className="relative z-10 flex w-72 max-w-[85vw] flex-col border-r border-slate-200 bg-white shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex h-16 items-center justify-between border-b border-slate-200 px-4">
              <div className="flex items-center gap-2">
                <span className="flex h-8 w-8 items-center justify-center rounded-md bg-blue-600 text-white">
                  <ShieldCheck size={18} weight="bold" aria-hidden="true" />
                </span>
                <span
                  id={drawerTitleId}
                  className="text-base font-semibold text-slate-900"
                >
                  Auditra AI
                </span>
              </div>
              <button
                ref={drawerCloseRef}
                type="button"
                onClick={() => setDrawerOpen(false)}
                aria-label="Close navigation menu"
                className="inline-flex h-10 w-10 items-center justify-center rounded-md text-slate-600 hover:bg-slate-100 hover:text-slate-900"
              >
                <X size={20} weight="bold" aria-hidden="true" />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto px-3 py-4">
              {renderNavLinks(() => setDrawerOpen(false))}
            </div>

            {account && (
              <div className="border-t border-slate-200 p-4">
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-sm font-semibold text-slate-900">
                    {account.full_name}
                  </span>
                  <RoleBadge role={account.role} />
                </div>
                <p className="mt-0.5 truncate text-xs text-slate-600">
                  {account.email}
                </p>
                <div className="mt-3 flex flex-col gap-1">
                  <Link
                    href="/settings/security"
                    onClick={() => setDrawerOpen(false)}
                    className="inline-flex min-h-[40px] items-center gap-2 rounded-md px-2.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                  >
                    <Key size={16} weight="bold" aria-hidden="true" />
                    <span>Security Settings</span>
                  </Link>
                  <button
                    type="button"
                    disabled={isLoggingOut}
                    onClick={() => void handleLogout()}
                    className="inline-flex min-h-[40px] items-center gap-2 rounded-md px-2.5 py-2 text-left text-sm font-medium text-rose-700 hover:bg-rose-50 disabled:opacity-60"
                  >
                    <SignOut size={16} weight="bold" aria-hidden="true" />
                    <span>{isLoggingOut ? "Signing out..." : "Sign out"}</span>
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Main content column */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 border-b border-slate-200 bg-white">
          <div className="flex min-h-[64px] items-center justify-between gap-3 px-4 py-2 sm:px-6">
            <div className="flex min-w-0 items-center gap-3">
              <button
                ref={menuButtonRef}
                type="button"
                onClick={() => setDrawerOpen(true)}
                aria-label="Open navigation menu"
                aria-expanded={drawerOpen}
                className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 lg:hidden"
              >
                <List size={20} weight="bold" aria-hidden="true" />
              </button>

              <div className="min-w-0">
                {breadcrumbs && breadcrumbs.length > 0 && (
                  <nav aria-label="Breadcrumb" className="mb-0.5 flex flex-wrap items-center gap-1 text-xs text-slate-500">
                    {breadcrumbs.map((crumb, idx) => (
                      <Fragment key={`${crumb.label}-${idx}`}>
                        {idx > 0 && (
                          <CaretRight size={11} weight="bold" aria-hidden="true" />
                        )}
                        {crumb.href ? (
                          <Link
                            href={crumb.href}
                            className="truncate hover:text-slate-800 hover:underline"
                          >
                            {crumb.label}
                          </Link>
                        ) : (
                          <span className="truncate font-medium text-slate-700">
                            {crumb.label}
                          </span>
                        )}
                      </Fragment>
                    ))}
                  </nav>
                )}
                <p className="truncate text-sm font-semibold text-slate-900 lg:hidden">
                  Auditra AI
                </p>
              </div>
            </div>

            {account ? (
              <div ref={profileContainerRef} className="relative">
                <button
                  type="button"
                  aria-haspopup="menu"
                  aria-expanded={profileMenuOpen}
                  aria-controls={profileMenuId}
                  onClick={() => setProfileMenuOpen((v) => !v)}
                  className="inline-flex min-h-[40px] items-center gap-2 rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-sm text-slate-800 hover:bg-slate-50"
                >
                  <RoleBadge role={account.role} />
                  <span className="hidden max-w-[160px] truncate font-medium sm:inline">
                    {account.full_name}
                  </span>
                  <CaretDown size={14} weight="bold" aria-hidden="true" />
                </button>

                {profileMenuOpen && (
                  <div
                    id={profileMenuId}
                    role="menu"
                    className="absolute right-0 mt-2 w-60 rounded-lg border border-slate-200 bg-white p-1.5 shadow-lg"
                  >
                    <div className="border-b border-slate-100 px-3 py-2">
                      <p className="truncate text-sm font-semibold text-slate-900">
                        {account.full_name}
                      </p>
                      <p className="truncate text-xs text-slate-600">
                        {account.email}
                      </p>
                    </div>
                    <Link
                      role="menuitem"
                      href="/settings/security"
                      onClick={() => setProfileMenuOpen(false)}
                      className="mt-1 flex min-h-[38px] items-center gap-2 rounded-md px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-100"
                    >
                      <Key size={15} weight="bold" aria-hidden="true" />
                      <span>Security Settings</span>
                    </Link>
                    <button
                      role="menuitem"
                      type="button"
                      disabled={isLoggingOut}
                      onClick={() => void handleLogout()}
                      className="flex min-h-[38px] w-full items-center gap-2 rounded-md px-3 py-1.5 text-left text-sm font-medium text-rose-700 hover:bg-rose-50 disabled:opacity-60"
                    >
                      <SignOut size={15} weight="bold" aria-hidden="true" />
                      <span>{isLoggingOut ? "Signing out..." : "Sign out"}</span>
                    </button>
                  </div>
                )}
              </div>
            ) : (
              <Link
                href="/login"
                className="inline-flex min-h-[40px] items-center rounded-md bg-blue-600 px-3.5 py-2 text-sm font-medium text-white hover:bg-blue-700"
              >
                Sign in
              </Link>
            )}
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1440px] flex-1 space-y-6 px-4 py-6 sm:px-6 lg:px-8">
          {logoutError && (
            <div
              role="alert"
              className="rounded-md border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-900"
            >
              {logoutError}
            </div>
          )}

          <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
            <div className="min-w-0 space-y-1">
              <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
                {title}
              </h1>
              {subtitle && (
                <p className="max-w-[70ch] text-sm leading-relaxed text-slate-600">
                  {subtitle}
                </p>
              )}
            </div>
            {actions && (
              <div className="flex flex-wrap items-center gap-2">{actions}</div>
            )}
          </div>

          {children}
        </main>
      </div>
    </div>
  );
}
