"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { usePathname, useRouter } from "next/navigation";
import {
  clearApiAuthHooks,
  fetchAuthMe,
  logoutSession,
  registerApiAuthHooks,
} from "./api";
import {
  applyAuthFailure,
  applyAuthSuccess,
  createInitialAuthState,
  getRoleHomePath,
  type AuthContextState,
} from "./auth-state";
import type { AccountRole, AuthAccount, AuthSessionState } from "./contracts-b2";

interface AuthContextValue extends AuthContextState {
  refreshSession: (options?: { force?: boolean }) => Promise<AuthSessionState | null>;
  setAuthenticatedSession: (session: AuthSessionState) => void;
  clearSession: (expired?: boolean) => void;
  logout: () => Promise<{ ok: boolean; error?: string }>;
  isManualLogoutPending: () => boolean;
}

const AuthContext = createContext<AuthContextValue | null>(null);

const PUBLIC_PATHS = new Set(["/", "/login", "/activate", "/status", "/unauthorized"]);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [state, setState] = useState<AuthContextState>(() =>
    createInitialAuthState(),
  );

  const generationRef = useRef(0);
  const csrfTokenRef = useRef<string | null>(null);
  const statusRef = useRef<AuthContextState["status"]>("loading");
  const inFlightRestoreRef = useRef<Promise<AuthSessionState | null> | null>(
    null,
  );
  const lastValidatedMsRef = useRef(0);
  const manualLogoutRef = useRef(false);
  const pathnameRef = useRef(pathname);

  useEffect(() => {
    pathnameRef.current = pathname;
  }, [pathname]);

  useEffect(() => {
    csrfTokenRef.current = state.csrfToken;
    statusRef.current = state.status;
  }, [state.csrfToken, state.status]);

  const setAuthenticatedSession = useCallback((session: AuthSessionState) => {
    manualLogoutRef.current = false;
    const gen = ++generationRef.current;
    csrfTokenRef.current = session.csrf_token;
    statusRef.current = "authenticated";
    lastValidatedMsRef.current = Date.now();
    setState((prev) => applyAuthSuccess(prev, gen, session));
  }, []);

  const clearSession = useCallback((expired: boolean = false) => {
    const gen = ++generationRef.current;
    csrfTokenRef.current = null;
    statusRef.current = "unauthenticated";
    setState((prev) => applyAuthFailure(prev, gen, expired));
  }, []);

  const refreshSession = useCallback(
    async (options: { force?: boolean } = {}): Promise<AuthSessionState | null> => {
      if (inFlightRestoreRef.current && !options.force) {
        return inFlightRestoreRef.current;
      }

      const gen = ++generationRef.current;
      const promise = (async () => {
        const res = await fetchAuthMe();
        if (gen !== generationRef.current) {
          return null;
        }
        lastValidatedMsRef.current = Date.now();
        if (res.kind === "ok") {
          csrfTokenRef.current = res.payload.csrf_token;
          statusRef.current = "authenticated";
          setState((prev) => applyAuthSuccess(prev, gen, res.payload));
          return res.payload;
        }
        if (res.kind === "http_error" && res.httpStatus === 401) {
          const wasAuthenticated = statusRef.current === "authenticated";
          csrfTokenRef.current = null;
          statusRef.current = "unauthenticated";
          setState((prev) => applyAuthFailure(prev, gen, wasAuthenticated));
          return null;
        }
        // Network error during initial hydration: mark unauthenticated if we weren't authenticated yet
        // so /status and /login remain usable rather than stuck loading forever.
        if (statusRef.current === "loading") {
          csrfTokenRef.current = null;
          statusRef.current = "unauthenticated";
          setState((prev) => applyAuthFailure(prev, gen, false));
        }
        return null;
      })().finally(() => {
        if (inFlightRestoreRef.current === promise) {
          inFlightRestoreRef.current = null;
        }
      });

      inFlightRestoreRef.current = promise;
      return promise;
    },
    [],
  );

  useEffect(() => {
    registerApiAuthHooks({
      getCsrfToken: () => csrfTokenRef.current,
      onSessionExpired: () => {
        clearSession(true);
        const currentPath = pathnameRef.current;
        if (!PUBLIC_PATHS.has(currentPath)) {
          const nextQuery =
            currentPath && currentPath.startsWith("/")
              ? `&next=${encodeURIComponent(currentPath)}`
              : "";
          router.replace(`/login?reason=expired${nextQuery}`);
        }
      },
      onCsrfErrorRefresh: async () => {
        await refreshSession({ force: true });
      },
    });
    return () => {
      clearApiAuthHooks();
    };
  }, [clearSession, refreshSession, router]);

  useEffect(() => {
    void refreshSession();
  }, [refreshSession]);

  useEffect(() => {
    const handleRevalidate = () => {
      if (statusRef.current !== "authenticated") {
        return;
      }
      if (Date.now() - lastValidatedMsRef.current < 5000) {
        return;
      }
      void refreshSession();
    };

    const handlePageShow = (event: PageTransitionEvent) => {
      if (event.persisted || statusRef.current === "authenticated") {
        void refreshSession({ force: true });
      }
    };

    window.addEventListener("focus", handleRevalidate);
    window.addEventListener("pageshow", handlePageShow);
    return () => {
      window.removeEventListener("focus", handleRevalidate);
      window.removeEventListener("pageshow", handlePageShow);
    };
  }, [refreshSession]);

  const logout = useCallback(async (): Promise<{ ok: boolean; error?: string }> => {
    manualLogoutRef.current = true;
    const res = await logoutSession();
    if (res.kind === "ok") {
      clearSession(false);
      router.replace("/login");
      return { ok: true };
    }
    if (res.kind === "http_error" && res.httpStatus === 401) {
      clearSession(false);
      router.replace("/login");
      return { ok: true };
    }
    manualLogoutRef.current = false;
    return {
      ok: false,
      error: res.message,
    };
  }, [clearSession, router]);

  const isManualLogoutPending = useCallback(() => manualLogoutRef.current, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      ...state,
      refreshSession,
      setAuthenticatedSession,
      clearSession,
      logout,
      isManualLogoutPending,
    }),
    [clearSession, isManualLogoutPending, logout, refreshSession, setAuthenticatedSession, state],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within an AuthProvider.");
  }
  return ctx;
}

export function useRoleGuard(allowedRoles: readonly AccountRole[]): {
  ready: boolean;
  account: AuthAccount | null;
} {
  const { status, account, expiredReason, isManualLogoutPending } = useAuth();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (status === "loading") {
      return;
    }
    if (status === "unauthenticated" || !account) {
      if (isManualLogoutPending()) {
        router.replace("/login");
        return;
      }
      const reasonParam = expiredReason ? "reason=expired&" : "";
      const nextParam =
        pathname && pathname.startsWith("/")
          ? `next=${encodeURIComponent(pathname)}`
          : "";
      const qs = `${reasonParam}${nextParam}`;
      router.replace(qs ? `/login?${qs}` : "/login");
      return;
    }
    if (!allowedRoles.includes(account.role)) {
      router.replace("/unauthorized");
    }
  }, [account, allowedRoles, expiredReason, isManualLogoutPending, pathname, router, status]);

  if (status !== "authenticated" || !account || !allowedRoles.includes(account.role)) {
    return { ready: false, account: null };
  }

  return { ready: true, account };
}

export { getRoleHomePath };
