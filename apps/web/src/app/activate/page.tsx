"use client";

import { Suspense, useEffect, useId, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  CheckCircle,
  Eye,
  EyeSlash,
  Key,
  ShieldCheck,
  WarningCircle,
} from "@phosphor-icons/react";
import {
  completeAccountActivation,
  validateActivationToken,
} from "@/lib/api";
import type { ActivationValidationDto } from "@/lib/contracts-b2";
import { formatIstDateTime } from "@/lib/datetime";
import { FormField, INPUT_BASE_CLASS } from "@/components/ui/FormField";
import { SkeletonBlock } from "@/components/ui/Skeleton";

type ValidationState =
  | { kind: "missing" }
  | { kind: "loading" }
  | { kind: "valid"; info: ActivationValidationDto }
  | { kind: "invalid"; message: string };

function ActivateContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const token = searchParams.get("token")?.trim() ?? "";

  const [validationState, setValidationState] = useState<ValidationState>(() =>
    token ? { kind: "loading" } : { kind: "missing" },
  );
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [activatedSuccess, setActivatedSuccess] = useState(false);

  const passwordId = useId();
  const confirmId = useId();

  useEffect(() => {
    if (!token) {
      setValidationState({ kind: "missing" });
      return;
    }

    let cancelled = false;
    setValidationState({ kind: "loading" });

    void validateActivationToken(token).then((res) => {
      if (cancelled) {
        return;
      }
      if (res.kind === "ok" && res.payload.valid) {
        setValidationState({ kind: "valid", info: res.payload });
        return;
      }
      setValidationState({
        kind: "invalid",
        message:
          res.kind === "ok"
            ? "This activation link is no longer valid."
            : res.message,
      });
    });

    return () => {
      cancelled = true;
    };
  }, [token]);

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isSubmitting || validationState.kind !== "valid") {
      return;
    }

    if (!password) {
      setSubmitError("Enter a password that meets the account policy.");
      return;
    }
    if (password !== confirmPassword) {
      setSubmitError("Password and confirmation do not match.");
      return;
    }

    setIsSubmitting(true);
    setSubmitError(null);

    const res = await completeAccountActivation(token, password);
    if (res.kind === "ok") {
      setPassword("");
      setConfirmPassword("");
      setActivatedSuccess(true);
      window.setTimeout(() => {
        router.replace("/login?activated=1");
      }, 900);
      return;
    }

    setIsSubmitting(false);
    setSubmitError(res.message);
  };

  return (
    <div className="min-h-[100dvh] bg-[var(--surface-page)] px-4 py-10 sm:px-6">
      <div className="mx-auto max-w-md space-y-6">
        <div className="flex items-center justify-between">
          <Link href="/login" className="inline-flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-md bg-blue-600 text-white">
              <ShieldCheck size={18} weight="bold" aria-hidden="true" />
            </span>
            <span className="text-base font-semibold text-slate-900">
              Auditra AI
            </span>
          </Link>
          <Link
            href="/login"
            className="text-sm font-medium text-blue-700 hover:underline"
          >
            Back to Sign in
          </Link>
        </div>

        <main className="rounded-lg border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
          {validationState.kind === "loading" && (
            <div className="space-y-4" aria-busy="true">
              <SkeletonBlock className="h-6 w-48" />
              <SkeletonBlock className="h-4 w-full" />
              <SkeletonBlock className="h-10 w-full" />
              <SkeletonBlock className="h-10 w-full" />
            </div>
          )}

          {validationState.kind === "missing" && (
            <div className="space-y-4" role="alert">
              <div className="flex items-start gap-2.5 text-rose-900">
                <WarningCircle
                  size={20}
                  weight="bold"
                  aria-hidden="true"
                  className="mt-0.5 shrink-0 text-rose-700"
                />
                <div className="space-y-1">
                  <h1 className="text-lg font-semibold text-slate-900">
                    Activation token missing
                  </h1>
                  <p className="text-sm text-slate-600">
                    Open the complete activation link provided by your
                    administrator.
                  </p>
                </div>
              </div>
              <Link
                href="/login"
                className="inline-flex min-h-[40px] items-center rounded-md border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Go to Sign in
              </Link>
            </div>
          )}

          {validationState.kind === "invalid" && (
            <div className="space-y-4" role="alert">
              <div className="flex items-start gap-2.5 text-rose-900">
                <WarningCircle
                  size={20}
                  weight="bold"
                  aria-hidden="true"
                  className="mt-0.5 shrink-0 text-rose-700"
                />
                <div className="space-y-1">
                  <h1 className="text-lg font-semibold text-slate-900">
                    Activation link unavailable
                  </h1>
                  <p className="text-sm text-slate-700">
                    {validationState.message}
                  </p>
                  <p className="text-xs text-slate-500">
                    Activation links are single-use and expire automatically. Ask
                    an administrator to issue a new activation link.
                  </p>
                </div>
              </div>
              <Link
                href="/login"
                className="inline-flex min-h-[40px] items-center rounded-md border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Return to Sign in
              </Link>
            </div>
          )}

          {validationState.kind === "valid" && (
            <div className="space-y-5">
              <div className="space-y-1">
                <h1 className="text-xl font-semibold text-slate-900">
                  Activate your Auditra account
                </h1>
                <p className="text-sm text-slate-600">
                  Set an initial password for{" "}
                  <span className="font-semibold text-slate-900">
                    {validationState.info.full_name}
                  </span>{" "}
                  ({validationState.info.email}).
                </p>
                <p className="text-xs text-slate-500">
                  Link expires: {formatIstDateTime(validationState.info.expires_at)}
                </p>
              </div>

              {activatedSuccess ? (
                <div
                  role="status"
                  className="flex items-start gap-2.5 rounded-md border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-950"
                >
                  <CheckCircle
                    size={18}
                    weight="bold"
                    aria-hidden="true"
                    className="mt-0.5 shrink-0 text-emerald-700"
                  />
                  <div>
                    <p className="font-semibold">Account activated</p>
                    <p className="text-xs">Redirecting to sign in...</p>
                  </div>
                </div>
              ) : (
                <form
                  onSubmit={(e) => void handleSubmit(e)}
                  noValidate
                  className="space-y-4"
                >
                  {submitError && (
                    <div
                      role="alert"
                      className="flex items-start gap-2 rounded-md border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-900"
                    >
                      <WarningCircle
                        size={17}
                        weight="bold"
                        aria-hidden="true"
                        className="mt-0.5 shrink-0 text-rose-700"
                      />
                      <span>{submitError}</span>
                    </div>
                  )}

                  <FormField
                    id={passwordId}
                    label="New password"
                    required
                    helper={
                      validationState.info.password_policy ??
                      "Follow your organization password requirements enforced by the server."
                    }
                  >
                    <div className="relative">
                      <input
                        id={passwordId}
                        type={showPassword ? "text" : "password"}
                        autoComplete="new-password"
                        required
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                        disabled={isSubmitting}
                        className={`${INPUT_BASE_CLASS} pr-11`}
                      />
                      <button
                        type="button"
                        onClick={() => setShowPassword((v) => !v)}
                        aria-label={
                          showPassword ? "Hide password" : "Show password"
                        }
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

                  <FormField
                    id={confirmId}
                    label="Confirm new password"
                    required
                  >
                    <input
                      id={confirmId}
                      type={showPassword ? "text" : "password"}
                      autoComplete="new-password"
                      required
                      value={confirmPassword}
                      onChange={(e) => setConfirmPassword(e.target.value)}
                      disabled={isSubmitting}
                      className={INPUT_BASE_CLASS}
                    />
                  </FormField>

                  <button
                    type="submit"
                    disabled={isSubmitting}
                    className="inline-flex min-h-[44px] w-full items-center justify-center gap-2 rounded-md bg-blue-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    <Key size={17} weight="bold" aria-hidden="true" />
                    <span>
                      {isSubmitting ? "Activating..." : "Activate account"}
                    </span>
                  </button>
                </form>
              )}
            </div>
          )}
        </main>
      </div>
    </div>
  );
}

export default function ActivatePage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-[100dvh] items-center justify-center bg-[var(--surface-page)] p-6 text-sm text-slate-600">
          Validating activation link...
        </div>
      }
    >
      <ActivateContent />
    </Suspense>
  );
}
