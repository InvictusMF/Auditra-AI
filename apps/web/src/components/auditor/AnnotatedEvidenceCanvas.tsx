"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowsOutSimple,
  CaretLeft,
  CaretRight,
  Eye,
  EyeSlash,
  ImageBroken,
  Lock,
  X,
} from "@phosphor-icons/react";
import { getPrivateMediaFile } from "@/lib/api";
import {
  computeContainImageRect,
  filterValidRegionsForEvidence,
  projectRegionToPixels,
  type RenderedImageRect,
} from "@/lib/bounding-overlay";
import type {
  BoundingRegionDto,
  UploadedEvidenceB2Dto,
} from "@/lib/contracts-b2";
import { formatIstDateTime } from "@/lib/datetime";
import { formatByteSize } from "@/lib/evidence-validation";

interface AnnotatedEvidenceCanvasProps {
  auditId: string;
  ruleId: string;
  evidenceList: readonly UploadedEvidenceB2Dto[];
  selectedIndex: number;
  onSelectIndex: (idx: number) => void;
  boundingRegions: readonly BoundingRegionDto[];
  showOverlay: boolean;
  onToggleOverlay: () => void;
  isHistorical?: boolean;
  onAccessDenied?: (status: number, message: string) => void;
}

export function AnnotatedEvidenceCanvas({
  auditId,
  ruleId,
  evidenceList,
  selectedIndex,
  onSelectIndex,
  boundingRegions,
  showOverlay,
  onToggleOverlay,
  isHistorical = false,
  onAccessDenied,
}: AnnotatedEvidenceCanvasProps) {
  const activeEvidence = evidenceList[selectedIndex] ?? evidenceList[0] ?? null;

  const [imageState, setImageState] = useState<
    | { status: "idle" }
    | { status: "loading"; evidenceId: string }
    | {
        status: "loaded";
        evidenceId: string;
        objectUrl: string;
        contentType: string;
      }
    | { status: "error"; evidenceId: string; message: string }
  >({ status: "idle" });

  const [isZoomOpen, setIsZoomOpen] = useState(false);
  const [suppressedKeys, setSuppressedKeys] = useState<string[]>([]);
  const [naturalDims, setNaturalDims] = useState<{ w: number; h: number } | null>(
    null,
  );
  const [inlineRect, setInlineRect] = useState<RenderedImageRect | null>(null);
  const [zoomRect, setZoomRect] = useState<RenderedImageRect | null>(null);

  const inlineStageRef = useRef<HTMLDivElement | null>(null);
  const zoomStageRef = useRef<HTMLDivElement | null>(null);
  const enlargeBtnRef = useRef<HTMLButtonElement | null>(null);
  const zoomCloseBtnRef = useRef<HTMLButtonElement | null>(null);
  const wasZoomOpenRef = useRef(false);
  const activeObjectUrlRef = useRef<string | null>(null);
  const loadGenRef = useRef(0);

  const revokeUrl = useCallback(() => {
    if (activeObjectUrlRef.current) {
      URL.revokeObjectURL(activeObjectUrlRef.current);
      activeObjectUrlRef.current = null;
    }
  }, []);

  useEffect(() => {
    return () => {
      revokeUrl();
    };
  }, [revokeUrl]);

  useEffect(() => {
    if (!activeEvidence) {
      revokeUrl();
      setImageState({ status: "idle" });
      setNaturalDims(null);
      return;
    }

    const evId = activeEvidence.evidence_id;
    const gen = ++loadGenRef.current;
    const controller = new AbortController();

    revokeUrl();
    setNaturalDims(null);
    setInlineRect(null);
    setZoomRect(null);
    setImageState({ status: "loading", evidenceId: evId });

    void getPrivateMediaFile({
      kind: "evidence",
      id: evId,
      privateUrl: activeEvidence.private_url,
      signal: controller.signal,
    }).then((res) => {
      if (controller.signal.aborted || gen !== loadGenRef.current) {
        return;
      }
      if (res.kind === "ok") {
        const objUrl = URL.createObjectURL(res.payload.blob);
        revokeUrl();
        activeObjectUrlRef.current = objUrl;
        setImageState({
          status: "loaded",
          evidenceId: evId,
          objectUrl: objUrl,
          contentType: res.payload.contentType,
        });
        return;
      }
      if (res.kind === "network_error" && res.aborted) {
        return;
      }
      if (
        res.kind === "http_error" &&
        (res.httpStatus === 403 || res.httpStatus === 404) &&
        onAccessDenied
      ) {
        onAccessDenied(res.httpStatus, res.message);
      }
      setImageState({
        status: "error",
        evidenceId: evId,
        message: res.message,
      });
    });

    return () => {
      controller.abort();
    };
  }, [activeEvidence, onAccessDenied, revokeUrl]);

  const recomputeRects = useCallback(() => {
    if (!naturalDims) {
      setInlineRect(null);
      setZoomRect(null);
      return;
    }
    if (inlineStageRef.current) {
      const box = inlineStageRef.current.getBoundingClientRect();
      setInlineRect(
        computeContainImageRect({
          containerWidth: box.width,
          containerHeight: box.height,
          naturalWidth: naturalDims.w,
          naturalHeight: naturalDims.h,
        }),
      );
    }
    if (isZoomOpen && zoomStageRef.current) {
      const box = zoomStageRef.current.getBoundingClientRect();
      setZoomRect(
        computeContainImageRect({
          containerWidth: box.width,
          containerHeight: box.height,
          naturalWidth: naturalDims.w,
          naturalHeight: naturalDims.h,
        }),
      );
    }
  }, [isZoomOpen, naturalDims]);

  useEffect(() => {
    recomputeRects();
    const observers: ResizeObserver[] = [];
    if (typeof ResizeObserver !== "undefined") {
      if (inlineStageRef.current) {
        const ro = new ResizeObserver(() => recomputeRects());
        ro.observe(inlineStageRef.current);
        observers.push(ro);
      }
      if (isZoomOpen && zoomStageRef.current) {
        const ro = new ResizeObserver(() => recomputeRects());
        ro.observe(zoomStageRef.current);
        observers.push(ro);
      }
    }
    window.addEventListener("resize", recomputeRects);
    window.addEventListener("orientationchange", recomputeRects);
    return () => {
      for (const ro of observers) {
        ro.disconnect();
      }
      window.removeEventListener("resize", recomputeRects);
      window.removeEventListener("orientationchange", recomputeRects);
    };
  }, [isZoomOpen, recomputeRects]);

  useEffect(() => {
    if (isZoomOpen) {
      wasZoomOpenRef.current = true;
      const t = window.setTimeout(() => zoomCloseBtnRef.current?.focus(), 0);
      const onKey = (e: KeyboardEvent) => {
        if (e.key === "Escape") {
          setIsZoomOpen(false);
        } else if (e.key === "ArrowLeft" && selectedIndex > 0) {
          onSelectIndex(selectedIndex - 1);
        } else if (
          e.key === "ArrowRight" &&
          selectedIndex < evidenceList.length - 1
        ) {
          onSelectIndex(selectedIndex + 1);
        }
      };
      window.addEventListener("keydown", onKey);
      return () => {
        window.clearTimeout(t);
        window.removeEventListener("keydown", onKey);
      };
    } else if (wasZoomOpenRef.current) {
      wasZoomOpenRef.current = false;
      enlargeBtnRef.current?.focus();
    }
  }, [evidenceList.length, isZoomOpen, onSelectIndex, selectedIndex]);

  if (!activeEvidence) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-6 text-center text-sm text-slate-600">
        No submitted evidence photographs for this rule in the selected view.
      </div>
    );
  }

  const validRegions = isHistorical
    ? []
    : filterValidRegionsForEvidence(
        boundingRegions,
        activeEvidence.evidence_id,
      );

  const visibleRegions = validRegions.filter(
    (reg, idx) => !suppressedKeys.includes(`${reg.evidence_id}-${idx}-${reg.label}`),
  );

  const toggleSuppressRegion = (key: string) => {
    setSuppressedKeys((prev) =>
      prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key],
    );
  };

  const renderOverlayBoxes = (rect: RenderedImageRect | null) => {
    if (!showOverlay || !rect || visibleRegions.length === 0) {
      return null;
    }
    return (
      <div
        aria-label="Validated bounding region overlays"
        className="pointer-events-none absolute inset-0"
      >
        {visibleRegions.map((reg, idx) => {
          const px = projectRegionToPixels(reg, rect);
          return (
            <div
              key={`${reg.evidence_id}-${idx}-${reg.label}`}
              style={{
                left: `${px.left}px`,
                top: `${px.top}px`,
                width: `${px.width}px`,
                height: `${px.height}px`,
              }}
              className="absolute rounded border-2 border-blue-600 bg-blue-500/10"
            >
              <span className="inline-block max-w-full truncate rounded-br bg-blue-600 px-1.5 py-0.5 text-[11px] font-semibold text-white shadow-xs">
                {reg.label}
              </span>
            </div>
          );
        })}
      </div>
    );
  };

  return (
    <section
      aria-label="Submitted evidence photograph"
      className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 shadow-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-700">
            <Lock size={12} weight="bold" aria-hidden="true" />
            <span>Private Evidence</span>
          </span>
          <span className="font-mono text-xs text-slate-600">
            {activeEvidence.evidence_id}
          </span>
          {isHistorical && (
            <span className="rounded-md border border-slate-300 bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
              Historical (Read-Only)
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {!isHistorical && (
            <button
              type="button"
              aria-pressed={showOverlay}
              onClick={onToggleOverlay}
              className={`inline-flex min-h-[36px] items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-medium transition-colors ${
                showOverlay
                  ? "border-blue-300 bg-blue-50 text-blue-800"
                  : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
              }`}
            >
              {showOverlay ? (
                <Eye size={14} weight="bold" aria-hidden="true" />
              ) : (
                <EyeSlash size={14} weight="bold" aria-hidden="true" />
              )}
              <span>Overlay labels: {showOverlay ? "On" : "Off"}</span>
            </button>
          )}

          {imageState.status === "loaded" && (
            <button
              ref={enlargeBtnRef}
              type="button"
              onClick={() => setIsZoomOpen(true)}
              className="inline-flex min-h-[36px] items-center gap-1.5 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <ArrowsOutSimple size={14} weight="bold" aria-hidden="true" />
              <span>Enlarge</span>
            </button>
          )}
        </div>
      </div>

      {/* Photo Stage */}
      {imageState.status === "loading" || imageState.status === "idle" ? (
        <div
          aria-busy="true"
          className="flex h-[320px] flex-col items-center justify-center gap-2 rounded-md border border-slate-200 bg-slate-100 p-6"
        >
          <div className="h-36 w-full max-w-sm animate-pulse rounded bg-slate-200" />
          <p className="text-xs text-slate-600">
            Streaming private evidence bytes...
          </p>
        </div>
      ) : imageState.status === "error" ? (
        <div
          role="alert"
          className="flex h-[260px] flex-col items-center justify-center gap-2 rounded-md border border-rose-200 bg-rose-50/70 p-6 text-center text-xs text-rose-800"
        >
          <ImageBroken size={26} weight="bold" aria-hidden="true" />
          <p className="font-semibold text-slate-900">
            Unable to load evidence image
          </p>
          <p>{imageState.message}</p>
        </div>
      ) : (
        <div
          ref={inlineStageRef}
          className="relative flex h-[340px] w-full items-center justify-center overflow-hidden rounded-md border border-slate-200 bg-slate-950/5 sm:h-[400px]"
        >
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={imageState.objectUrl}
            alt={`Evidence ${activeEvidence.evidence_id} for audit ${auditId}, rule ${ruleId}`}
            onLoad={(e) => {
              setNaturalDims({
                w: e.currentTarget.naturalWidth,
                h: e.currentTarget.naturalHeight,
              });
            }}
            className="h-full w-full object-contain"
          />
          {renderOverlayBoxes(inlineRect)}
        </div>
      )}

      {/* Multi-view selector */}
      {evidenceList.length > 1 && (
        <div className="flex flex-wrap items-center gap-2">
          {evidenceList.map((ev, idx) => (
            <button
              key={ev.evidence_id}
              type="button"
              onClick={() => onSelectIndex(idx)}
              className={`min-h-[34px] rounded-md border px-2.5 py-1 font-mono text-xs ${
                idx === selectedIndex
                  ? "border-blue-600 bg-blue-50 font-semibold text-blue-800"
                  : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
              }`}
            >
              Photo {idx + 1}
            </button>
          ))}
        </div>
      )}

      {/* Quality Warnings */}
      {activeEvidence.quality_warnings.length > 0 && (
        <div
          role="status"
          className="space-y-1 rounded-md border border-amber-300 bg-amber-50 px-3 py-2.5 text-xs text-amber-950"
        >
          <p className="font-semibold">Image quality warnings</p>
          {activeEvidence.quality_warnings.map((w, i) => (
            <p key={`${w.code}-${i}`}>
              <span className="font-mono uppercase">[{w.code}]</span>{" "}
              {w.guidance}
            </p>
          ))}
        </div>
      )}

      <dl className="grid grid-cols-1 gap-3 border-t border-slate-100 pt-3 text-xs text-slate-600 sm:grid-cols-2 xl:grid-cols-3">
        <div>
          <dt className="font-medium text-slate-500">Media & Size</dt>
          <dd className="font-mono tabular-nums text-slate-800">
            {imageState.status === "loaded"
              ? imageState.contentType
              : activeEvidence.media_type}{" "}
            · {formatByteSize(activeEvidence.byte_size)}
          </dd>
        </div>
        <div>
          <dt className="font-medium text-slate-500">Uploaded</dt>
          <dd className="font-mono tabular-nums text-slate-800">
            {formatIstDateTime(activeEvidence.uploaded_at)}
          </dd>
        </div>
        <div>
          <dt className="font-medium text-slate-500">Valid Overlays</dt>
          <dd className="font-mono text-slate-800">
            {visibleRegions.length}/{validRegions.length} visible on this photo
          </dd>
        </div>
      </dl>

      {validRegions.length > 0 && !isHistorical && (
        <div className="space-y-1.5 border-t border-slate-100 pt-3">
          <p className="text-xs font-medium text-slate-700">
            Overlay region text alternative &amp; box suppression
          </p>
          <ul className="space-y-1 text-xs">
            {validRegions.map((reg, idx) => {
              const key = `${reg.evidence_id}-${idx}-${reg.label}`;
              const hidden = suppressedKeys.includes(key);
              return (
                <li
                  key={key}
                  className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5"
                >
                  <span className={hidden ? "text-slate-400 line-through" : "text-slate-800"}>
                    {reg.label}{" "}
                    <span className="font-mono text-[11px] text-slate-500">
                      [{reg.x_min.toFixed(2)}, {reg.y_min.toFixed(2)} → {reg.x_max.toFixed(2)}, {reg.y_max.toFixed(2)}]
                    </span>
                  </span>
                  <button
                    type="button"
                    onClick={() => toggleSuppressRegion(key)}
                    className="rounded border border-slate-300 bg-white px-2 py-0.5 text-[11px] font-medium text-slate-700 hover:bg-slate-100"
                  >
                    {hidden ? "Restore box" : "Suppress box"}
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {/* Fullscreen Zoom Modal */}
      {isZoomOpen && imageState.status === "loaded" && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={`Enlarged evidence ${activeEvidence.evidence_id}`}
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/85 p-3 sm:p-6"
          onClick={() => setIsZoomOpen(false)}
        >
          <div
            className="flex h-[90dvh] w-full max-w-6xl flex-col overflow-hidden rounded-lg border border-slate-700 bg-slate-900 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-3 border-b border-slate-800 px-4 py-3 text-slate-100">
              <div className="flex min-w-0 items-center gap-3">
                <span className="truncate font-mono text-xs">
                  {activeEvidence.evidence_id}
                </span>
                {evidenceList.length > 1 && (
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      disabled={selectedIndex <= 0}
                      onClick={() => onSelectIndex(selectedIndex - 1)}
                      aria-label="Previous photo"
                      className="inline-flex h-8 w-8 items-center justify-center rounded border border-slate-700 text-slate-200 hover:bg-slate-800 disabled:opacity-40"
                    >
                      <CaretLeft size={14} weight="bold" aria-hidden="true" />
                    </button>
                    <span className="font-mono text-xs text-slate-300">
                      {selectedIndex + 1}/{evidenceList.length}
                    </span>
                    <button
                      type="button"
                      disabled={selectedIndex >= evidenceList.length - 1}
                      onClick={() => onSelectIndex(selectedIndex + 1)}
                      aria-label="Next photo"
                      className="inline-flex h-8 w-8 items-center justify-center rounded border border-slate-700 text-slate-200 hover:bg-slate-800 disabled:opacity-40"
                    >
                      <CaretRight size={14} weight="bold" aria-hidden="true" />
                    </button>
                  </div>
                )}
              </div>

              <button
                ref={zoomCloseBtnRef}
                type="button"
                onClick={() => setIsZoomOpen(false)}
                aria-label="Close enlarged photograph"
                className="inline-flex h-10 w-10 items-center justify-center rounded-md text-slate-300 hover:bg-slate-800 hover:text-white"
              >
                <X size={18} weight="bold" aria-hidden="true" />
              </button>
            </div>

            <div
              ref={zoomStageRef}
              className="relative flex flex-1 items-center justify-center overflow-hidden bg-slate-950 p-4"
            >
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={imageState.objectUrl}
                alt={`Enlarged evidence ${activeEvidence.evidence_id}`}
                className="h-full w-full object-contain"
              />
              {renderOverlayBoxes(zoomRect)}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
