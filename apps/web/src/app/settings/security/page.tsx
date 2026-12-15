"use client";

import { useId, useState } from "react";
import { CheckCircle, Eye, EyeSlash, Key, WarningCircle } from "@phosphor-icons/react";
import { AppShell } from "@/components/shell/AppShell";
import { FormField, INPUT_BASE_CLASS } from "@/components/ui/FormField";
import { WorkspaceSkeleton } from "@/components/ui/Skeleton";
import { changeAccountPassword } from "@/lib/api";
import { getRoleHomePath, useAuth, useRoleGuard } from "@/lib/auth-context";
import { ACCOUNT_ROLES } from "@/lib/contracts-b2";

export default function SecuritySettingsPage() {
  const { ready, account } = useRoleGuard(ACCOUNT_ROLES);
  const { setAuthenticatedSession } = useAuth();

  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPasswords, setShowPasswords] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const curId = useId();
  const newId = useId();
  const confId = useId();

  if (!ready || !account) {
    return (
      <main className="mx-auto max-w-4xl px-4 py-10">
        <WorkspaceSkeleton label="Verifying session" />
      </main>
    );
  }

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isSaving) {
      return;
    }
    setSuccessMsg(null);

    if (!currentPassword || !newPassword) {
      setErrorMsg("Enter your current password and a new password.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setErrorMsg("New password and confirmation do not match.");
      return;
    }

    setIsSaving(true);
    setErrorMsg(null);

    const res = await changeAccountPassword(currentPassword, newPassword);
    setIsSaving(false);

    if (res.kind === "ok") {
      setAuthenticatedSession(res.payload);
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setSuccessMsg(
        "Password updated and session rotated. Other active sessions have been revoked.",
      );
      return;
    }

    setErrorMsg(res.message);
  };

  return (
    <AppShell
      title="Security Settings"
      subtitle="Update your account password. Changing your password immediately rotates your session and revokes prior sessions."
      breadcrumbs={[
        { label: "Workspace", href: getRoleHomePath(account.role) },
        { label: "Security Settings" },
      ]}
    >
      <section className="max-w-lg rounded-lg border border-slate-200 bg-white p-6 shadow-xs">
        <form onSubmit={(e) => void handleSubmit(e)} noValidate className="space-y-4">
          {errorMsg && (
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
              <span>{errorMsg}</span>
            </div>
          )}

          {successMsg && (
            <div
              role="status"
              className="flex items-start gap-2 rounded-md border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-950"
            >
              <CheckCircle
                size={17}
                weight="bold"
                aria-hidden="true"
                className="mt-0.5 shrink-0 text-emerald-700"
              />
              <span>{successMsg}</span>
            </div>
          )}

          <FormField id={curId} label="Current password" required>
            <input
              id={curId}
              type={showPasswords ? "text" : "password"}
              autoComplete="current-password"
              required
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              disabled={isSaving}
              className={INPUT_BASE_CLASS}
            />
          </FormField>

          <FormField
            id={newId}
            label="New password"
            required
            helper="Validated against the server password policy."
          >
            <input
              id={newId}
              type={showPasswords ? "text" : "password"}
              autoComplete="new-password"
              required
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              disabled={isSaving}
              className={INPUT_BASE_CLASS}
            />
          </FormField>

          <FormField id={confId} label="Confirm new password" required>
            <input
              id={confId}
              type={showPasswords ? "text" : "password"}
              autoComplete="new-password"
              required
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              disabled={isSaving}
              className={INPUT_BASE_CLASS}
            />
          </FormField>

          <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
            <button
              type="button"
              onClick={() => setShowPasswords((v) => !v)}
              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              {showPasswords ? (
                <EyeSlash size={15} weight="bold" aria-hidden="true" />
              ) : (
                <Eye size={15} weight="bold" aria-hidden="true" />
              )}
              <span>{showPasswords ? "Hide passwords" : "Show passwords"}</span>
            </button>

            <button
              type="submit"
              disabled={isSaving}
              className="inline-flex min-h-[42px] items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <Key size={16} weight="bold" aria-hidden="true" />
              <span>{isSaving ? "Updating..." : "Update password"}</span>
            </button>
          </div>
        </form>
      </section>
    </AppShell>
  );
}
