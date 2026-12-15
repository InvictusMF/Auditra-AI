"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { ShieldCheck } from "@phosphor-icons/react";
import { getRoleHomePath, useAuth } from "@/lib/auth-context";
import { WorkspaceSkeleton } from "@/components/ui/Skeleton";

export default function HomePage() {
  const { status, account } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (status === "authenticated" && account) {
      router.replace(getRoleHomePath(account.role));
    } else if (status === "unauthenticated") {
      router.replace("/login");
    }
  }, [account, router, status]);

  return (
    <main className="mx-auto flex min-h-[100dvh] max-w-4xl flex-col justify-center px-4 py-10 sm:px-6">
      <div className="mb-6 flex items-center gap-2.5">
        <span className="flex h-8 w-8 items-center justify-center rounded-md bg-blue-600 text-white">
          <ShieldCheck size={18} weight="bold" aria-hidden="true" />
        </span>
        <span className="text-base font-semibold text-slate-900">
          Auditra AI
        </span>
      </div>
      <WorkspaceSkeleton label="Restoring session" />
    </main>
  );
}
