import type {
  AccountRole,
  AuthAccount,
  AuthSessionState,
} from "./contracts-b2";

export interface AuthContextState {
  status: "loading" | "authenticated" | "unauthenticated";
  account: AuthAccount | null;
  csrfToken: string | null;
  generation: number;
  expiredReason: boolean;
}

export function createInitialAuthState(): AuthContextState {
  return {
    status: "loading",
    account: null,
    csrfToken: null,
    generation: 0,
    expiredReason: false,
  };
}

export function applyAuthSuccess(
  prev: AuthContextState,
  generation: number,
  session: AuthSessionState,
): AuthContextState {
  if (generation < prev.generation) {
    return prev;
  }
  return {
    status: "authenticated",
    account: session.account,
    csrfToken: session.csrf_token,
    generation,
    expiredReason: false,
  };
}

export function applyAuthFailure(
  prev: AuthContextState,
  generation: number,
  expiredReason: boolean,
): AuthContextState {
  if (generation < prev.generation) {
    return prev;
  }
  return {
    status: "unauthenticated",
    account: null,
    csrfToken: null,
    generation,
    expiredReason,
  };
}

export function getRoleHomePath(role: AccountRole): string {
  if (role === "ADMIN") {
    return "/admin";
  }
  if (role === "DEALER") {
    return "/dealer";
  }
  return "/auditor";
}

export function isPathPermittedForRole(
  pathname: string,
  role: AccountRole,
): boolean {
  if (
    pathname === "/settings/security" ||
    pathname.startsWith("/settings/security?") ||
    pathname === "/status"
  ) {
    return true;
  }
  if (role === "ADMIN") {
    return pathname === "/admin" || pathname.startsWith("/admin/");
  }
  if (role === "DEALER") {
    return pathname === "/dealer" || pathname.startsWith("/dealer/");
  }
  return pathname === "/auditor" || pathname.startsWith("/auditor/");
}

export function resolvePostLoginPath(
  role: AccountRole,
  rawNext: string | null | undefined,
): string {
  const fallback = getRoleHomePath(role);
  if (!rawNext) {
    return fallback;
  }
  const trimmed = rawNext.trim();
  if (
    !trimmed.startsWith("/") ||
    trimmed.startsWith("//") ||
    trimmed.includes("\\") ||
    trimmed.startsWith("/login") ||
    trimmed.startsWith("/activate") ||
    trimmed.startsWith("/unauthorized")
  ) {
    return fallback;
  }

  const pathOnly = trimmed.split(/[?#]/)[0] ?? "";
  if (!isPathPermittedForRole(pathOnly, role)) {
    return fallback;
  }
  return trimmed;
}
