"use client";

import { Suspense, useEffect, useId, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  Camera,
  CheckCircle,
  ClipboardText,
  Eye,
  EyeSlash,
  Info,
  Pulse,
  ShieldCheck,
  SignIn,
  Storefront,
  WarningCircle,
} from "@phosphor-icons/react";
import { loginWithCredentials } from "@/lib/api";
import { getRoleHomePath, useAuth } from "@/lib/auth-context";
import { resolvePostLoginPath } from "@/lib/auth-state";
import { FormField, INPUT_BASE_CLASS } from "@/components/ui/FormField";

function LoginFormContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { status, account, setAuthenticatedSession } = useAuth();

  const reason = searchParams.get("reason");
  const activated = searchParams.get("activated");
  const nextParam = searchParams.get("next");

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [emailError, setEmailError] = useState<string | null>(null);
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [formError, setFormError] = useState<{
    message: string;
    detail?: string | null;
    tone: "error" | "warning";
  } | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const emailId = useId();
  const passwordId = useId();

  useEffect(() => {
    if (status === "authenticated" && account) {
      router.replace(resolvePostLoginPath(account.role, nextParam));
    }
  }, [account, nextParam, router, status]);

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isSubmitting) {
      return;
    }

    const trimmedEmail = email.trim();
    let hasError = false;
    if (!trimmedEmail || !trimmedEmail.includes("@")) {
      setEmailError("Enter a valid work email address.");
      hasError = true;
    } else {
      setEmailError(null);
    }

    if (!password) {
      setPasswordError("Enter your password.");
      hasError = true;
    } else {
      setPasswordError(null);
    }

    if (hasError) {
      return;
    }

    setIsSubmitting(true);
    setFormError(null);

    const result = await loginWithCredentials(trimmedEmail, password);
    if (result.kind === "ok") {
      setPassword("");
      setAuthenticatedSession(result.payload);
      router.replace(resolvePostLoginPath(result.payload.account.role, nextParam));
      return;
    }

    setIsSubmitting(false);
    if (result.kind === "http_error") {
      if (result.category === "account_inactive") {
        setFormError({
          tone: "warning",
          message: result.message,
          detail:
            "If your account is awaiting activation, use the link provided by your administrator. Disabled accounts require administrator reactivation.",
        });
      } else if (result.category === "rate_limited") {
        setFormError({
          tone: "warning",
          message: "Too many sign-in attempts.",
          detail: result.message,
        });
      } else {
        setFormError({
          tone: "error",
          message: result.message,
          detail: result.category === "invalid_credentials" ? null : result.detail,
        });
      }
      return;
    }

    setFormError({
      tone: "error",
      message: result.message,
    });
  };

  if (status === "authenticated" && account) {
    return (
      <div className="flex min-h-[100dvh] items-center justify-center bg-[var(--surface-page)] p-6">
        <p className="text-sm text-slate-600">
          Redirecting to {getRoleHomePath(account.role)}...
        </p>
      </div>
    );
  }

  return (
    <div className="min-h-[100dvh] bg-[var(--surface-page)] lg:grid lg:grid-cols-12">
      {/* Left context column — restrained enterprise identity */}
      <aside className="flex flex-col justify-between border-b border-slate-200 bg-white px-6 py-8 lg:col-span-5 lg:border-b-0 lg:border-r lg:px-12 lg:py-12">
        <div className="space-y-8">
          <div className="flex items-center gap-2.5">
            <span className="flex h-9 w-9 items-center justify-center rounded-md bg-blue-600 text-white shadow-xs">
              <ShieldCheck size={20} weight="bold" aria-hidden="true" />
            </span>
            <span className="text-lg font-semibold tracking-tight text-slate-900">
              Auditra AI
            </span>
          </div>

          <div className="space-y-3">
            <h1 className="text-2xl font-semibold tracking-tight text-slate-900 sm:text-3xl">
              Retail outlet compliance, verified end to end
            </h1>
            <p className="max-w-[48ch] text-sm leading-relaxed text-slate-600 sm:text-base">
              Role-scoped access for administrators, retail outlet dealers, and
              compliance auditors.
            </p>
          </div>

          <ul className="space-y-4 border-t border-slate-200 pt-6 text-sm">
            <li className="flex items-start gap-3">
              <Storefront
                size={18}
                weight="bold"
                aria-hidden="true"
                className="mt-0.5 shrink-0 text-blue-600"
              />
              <div>
                <p className="font-semibold text-slate-900">
                  Administrators
                </p>
                <p className="text-slate-600">
                  Provision accounts, manage outlets, publish versioned checklists,
                  and assign audits.
                </p>
              </div>
            </li>
            <li className="flex items-start gap-3">
              <Camera
                size={18}
                weight="bold"
                aria-hidden="true"
                className="mt-0.5 shrink-0 text-blue-600"
              />
              <div>
                <p className="font-semibold text-slate-900">Dealers</p>
                <p className="text-slate-600">
                  Capture JPEG or PNG rule photos, review quality warnings, save
                  drafts, and respond to retakes.
                </p>
              </div>
            </li>
            <li className="flex items-start gap-3">
              <ClipboardText
                size={18}
                weight="bold"
                aria-hidden="true"
                className="mt-0.5 shrink-0 text-blue-600"
              />
              <div>
                <p className="font-semibold text-slate-900">Auditors</p>
                <p className="text-slate-600">
                  Inspect private evidence, compare reference standards, weigh
                  advisory AI findings, and record final decisions.
                </p>
              </div>
            </li>
          </ul>
        </div>

        <div className="mt-8 flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-5 text-xs text-slate-500">
          <span>Accounts are provisioned by an organization administrator.</span>
          <Link
            href="/status"
            className="inline-flex items-center gap-1.5 font-medium text-slate-700 hover:text-blue-700 hover:underline"
          >
            <Pulse size={14} weight="bold" aria-hidden="true" />
            <span>System Status</span>
          </Link>
        </div>
      </aside>

      {/* Right form column */}
      <main className="flex items-center justify-center px-4 py-10 sm:px-8 lg:col-span-7">
        <div className="w-full max-w-md space-y-5 rounded-lg border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
          <div className="space-y-1">
            <h2 className="text-xl font-semibold tracking-tight text-slate-900">
              Sign in to your workspace
            </h2>
            <p className="text-sm text-slate-600">
              Enter the email and password for your activated Auditra account.
            </p>
          </div>

          {reason === "expired" && (
            <div
              role="status"
              className="flex items-start gap-2.5 rounded-md border border-amber-200 bg-amber-50 px-3.5 py-3 text-sm text-amber-950"
            >
              <Info
                size={18}
                weight="bold"
                aria-hidden="true"
                className="mt-0.5 shrink-0 text-amber-700"
              />
              <p>Your session expired or was signed out. Sign in again to continue.</p>
            </div>
          )}

          {activated === "1" && (
            <div
              role="status"
              className="flex items-start gap-2.5 rounded-md border border-emerald-200 bg-emerald-50 px-3.5 py-3 text-sm text-emerald-950"
            >
              <CheckCircle
                size={18}
                weight="bold"
                aria-hidden="true"
                className="mt-0.5 shrink-0 text-emerald-700"
              />
              <p>Account activated. Sign in with your email and new password.</p>
            </div>
          )}

          {formError && (
            <div
              role="alert"
              className={`flex items-start gap-2.5 rounded-md border px-3.5 py-3 text-sm ${
                formError.tone === "warning"
                  ? "border-amber-200 bg-amber-50 text-amber-950"
                  : "border-rose-200 bg-rose-50 text-rose-900"
              }`}
            >
              <WarningCircle
                size={18}
                weight="bold"
                aria-hidden="true"
                className={`mt-0.5 shrink-0 ${
                  formError.tone === "warning"
                    ? "text-amber-700"
                    : "text-rose-700"
                }`}
              />
              <div className="space-y-1">
                <p className="font-medium">{formError.message}</p>
                {formError.detail && (
                  <p className="text-xs opacity-90">{formError.detail}</p>
                )}
              </div>
            </div>
          )}

          <form onSubmit={(e) => void handleSubmit(e)} noValidate className="space-y-4">
            <FormField
              id={emailId}
              label="Email address"
              required
              error={emailError}
            >
              <input
                id={emailId}
                name="email"
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                aria-invalid={emailError ? true : undefined}
                aria-describedby={emailError ? `${emailId}-error` : undefined}
                placeholder="name@company.example"
                disabled={isSubmitting}
                className={INPUT_BASE_CLASS}
              />
            </FormField>

            <FormField
              id={passwordId}
              label="Password"
              required
              error={passwordError}
            >
              <div className="relative">
                <input
                  id={passwordId}
                  name="password"
                  type={showPassword ? "text" : "password"}
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  aria-invalid={passwordError ? true : undefined}
                  aria-describedby={
                    passwordError ? `${passwordId}-error` : undefined
                  }
                  disabled={isSubmitting}
                  className={`${INPUT_BASE_CLASS} pr-11`}
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((v) => !v)}
                  aria-label={showPassword ? "Hide password" : "Show password"}
                  aria-pressed={showPassword}
                  className="absolute right-1.5 top-1/2 inline-flex h-9 w-9 -translate-y-1/2 items-center justify-center rounded-md text-slate-500 hover:bg-slate-100 hover:text-slate-900"
                >
                  {showPassword ? (
                    <EyeSlash size={18} weight="bold" aria-hidden="true" />
                  ) : (
                    <Eye size={18} weight="bold" aria-hidden="true" />
                  )}
                </button>
              </div>
            </FormField>

            <button
              type="submit"
              disabled={isSubmitting}
              className="inline-flex min-h-[44px] w-full items-center justify-center gap-2 rounded-md bg-blue-600 px-4 py-2.5 text-sm font-semibold text-white shadow-xs transition-colors hover:bg-blue-700 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-60"
            >
              <SignIn size={17} weight="bold" aria-hidden="true" />
              <span>{isSubmitting ? "Signing in..." : "Sign in"}</span>
            </button>
          </form>

          <p className="border-t border-slate-100 pt-4 text-xs text-slate-500">
            New user? Open the activation link issued by your administrator to
            set your initial password.
          </p>
        </div>
      </main>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-[100dvh] items-center justify-center bg-[var(--surface-page)] p-6 text-sm text-slate-600">
          Loading sign-in form...
        </div>
      }
    >
      <LoginFormContent />
    </Suspense>
  );
}
