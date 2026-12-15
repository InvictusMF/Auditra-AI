"use client";

import { useEffect, useRef, useState } from "react";
import { ImageBroken, Lock } from "@phosphor-icons/react";
import { getPrivateMediaFile } from "@/lib/api";

interface PrivateImageProps {
  kind: "evidence" | "reference";
  id: string;
  privateUrl?: string | null;
  alt: string;
  className?: string;
  emptyLabel?: string;
}

export function PrivateImage({
  kind,
  id,
  privateUrl,
  alt,
  className = "max-h-64 w-full rounded object-contain",
  emptyLabel = "Loading private image...",
}: PrivateImageProps) {
  const [state, setState] = useState<
    | { status: "loading" }
    | { status: "loaded"; url: string }
    | { status: "error"; message: string }
  >({ status: "loading" });

  const activeUrlRef = useRef<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;

    setState({ status: "loading" });
    if (activeUrlRef.current) {
      URL.revokeObjectURL(activeUrlRef.current);
      activeUrlRef.current = null;
    }

    void getPrivateMediaFile({
      kind,
      id,
      privateUrl,
      signal: controller.signal,
    }).then((res) => {
      if (cancelled || controller.signal.aborted) {
        return;
      }
      if (res.kind === "ok") {
        const objUrl = URL.createObjectURL(res.payload.blob);
        activeUrlRef.current = objUrl;
        setState({ status: "loaded", url: objUrl });
        return;
      }
      if (res.kind === "network_error" && res.aborted) {
        return;
      }
      setState({ status: "error", message: res.message });
    });

    return () => {
      cancelled = true;
      controller.abort();
      if (activeUrlRef.current) {
        URL.revokeObjectURL(activeUrlRef.current);
        activeUrlRef.current = null;
      }
    };
  }, [id, kind, privateUrl]);

  if (state.status === "loading") {
    return (
      <div
        aria-busy="true"
        className="flex min-h-[140px] flex-col items-center justify-center gap-2 rounded-md border border-slate-200 bg-slate-100 p-4 text-center"
      >
        <div className="h-20 w-full max-w-[200px] animate-pulse rounded bg-slate-200" />
        <p className="inline-flex items-center gap-1 text-xs text-slate-600">
          <Lock size={12} weight="bold" aria-hidden="true" />
          <span>{emptyLabel}</span>
        </p>
      </div>
    );
  }

  if (state.status === "error") {
    return (
      <div
        role="alert"
        className="flex min-h-[120px] flex-col items-center justify-center gap-1.5 rounded-md border border-rose-200 bg-rose-50/70 p-4 text-center text-xs text-rose-800"
      >
        <ImageBroken size={20} weight="bold" aria-hidden="true" />
        <p className="font-medium">Unable to load private image</p>
        <p>{state.message}</p>
      </div>
    );
  }

  return (
    <div className="overflow-hidden rounded-md border border-slate-200 bg-slate-900/5 p-2">
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={state.url} alt={alt} className={className} />
    </div>
  );
}
