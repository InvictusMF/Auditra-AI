"use client";

import { useCallback, useEffect, useState } from "react";
import { ShieldCheck, ShieldWarning, Trash, Plus } from "@phosphor-icons/react";
import {
  getEvidencePrivacyStatus,
  getReferencePrivacyStatus,
  recordEvidencePrivacyClearance,
  recordReferencePrivacyClearance,
} from "@/lib/api-b3";
import type {
  MaskRegionDto,
  PrivacyClearanceDecision,
  PrivacyClearanceStatusDto,
} from "@/lib/contracts-b3";
import { PrivateImage } from "@/components/shared/PrivateImage";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { StatusBadge } from "@/components/ui/StatusBadge";

type Props =
  | {
      mode: "evidence";
      auditId: string;
      evidenceId: string;
      readOnly?: boolean;
      label?: string;
      onUpdated?: (status: PrivacyClearanceStatusDto) => void;
    }
  | {
      mode: "reference";
      referenceImageId: string;
      readOnly?: boolean;
      label?: string;
      onUpdated?: (status: PrivacyClearanceStatusDto) => void;
    };

function dispositionTone(disposition: string): "success" | "warning" | "danger" | "neutral" {
  if (disposition === "cleared") {
    return "success";
  }
  if (disposition.startsWith("blocked_consent")) {
    return "warning";
  }
  return "danger";
}

export function PrivacyClearancePanel(props: Props) {
  const [status, setStatus] = useState<PrivacyClearanceStatusDto | null>(null);
  const [regions, setRegions] = useState<MaskRegionDto[]>([]);
  const [reason, setReason] = useState("");
  const [draftXMin, setDraftXMin] = useState("0.1");
  const [draftYMin, setDraftYMin] = useState("0.1");
  const [draftXMax, setDraftXMax] = useState("0.4");
  const [draftYMax, setDraftYMax] = useState("0.4");
  const [draftMaskReason, setDraftMaskReason] = useState("pii_redaction");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const assetKey =
    props.mode === "evidence"
      ? `ev:${props.auditId}:${props.evidenceId}`
      : `ref:${props.referenceImageId}`;

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      const res =
        props.mode === "evidence"
          ? await getEvidencePrivacyStatus(props.auditId, props.evidenceId, { signal })
          : await getReferencePrivacyStatus(props.referenceImageId, { signal });
      if (signal?.aborted) {
        return;
      }
      setLoading(false);
      if (res.kind === "ok") {
        setStatus(res.payload);
        setRegions(res.payload.masked_regions);
        setReason(res.payload.clearance_note ?? "");
      } else if (!(res.kind === "network_error" && res.aborted)) {
        setError(res.message);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [assetKey],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const handleAddRegion = () => {
    setError(null);
    const x0 = Number(draftXMin);
    const y0 = Number(draftYMin);
    const x1 = Number(draftXMax);
    const y1 = Number(draftYMax);
    if (
      !Number.isFinite(x0) ||
      !Number.isFinite(y0) ||
      !Number.isFinite(x1) ||
      !Number.isFinite(y1) ||
      !(x0 >= 0 && x0 < x1 && x1 <= 1 && y0 >= 0 && y0 < y1 && y1 <= 1)
    ) {
      setError("Mask coordinates must satisfy 0 ≤ x_min < x_max ≤ 1 and 0 ≤ y_min < y_max ≤ 1.");
      return;
    }
    setRegions((prev) => [
      ...prev,
      {
        x_min: Number(x0.toFixed(4)),
        y_min: Number(y0.toFixed(4)),
        x_max: Number(x1.toFixed(4)),
        y_max: Number(y1.toFixed(4)),
        reason: draftMaskReason.trim() || "pii_redaction",
      },
    ]);
  };

  const handleSubmit = async (decision: PrivacyClearanceDecision) => {
    if (busy) {
      return;
    }
    setError(null);
    setNotice(null);
    if (decision === "clear_with_masks" && regions.length === 0) {
      setError("Add at least one opaque redaction rectangle before clearing with masks.");
      return;
    }
    if ((decision === "clear_no_mask" || decision === "withhold_manual") && !reason.trim()) {
      setError("Provide a short review reason before confirming this privacy decision.");
      return;
    }
    setBusy(true);
    const res =
      props.mode === "evidence"
        ? await recordEvidencePrivacyClearance({
            auditId: props.auditId,
            evidenceId: props.evidenceId,
            decision,
            maskRegions: decision === "clear_with_masks" ? regions : [],
            reason,
          })
        : await recordReferencePrivacyClearance({
            referenceImageId: props.referenceImageId,
            decision,
            maskRegions: decision === "clear_with_masks" ? regions : [],
            reason,
          });
    setBusy(false);
    if (res.kind === "ok") {
      setStatus(res.payload);
      setRegions(res.payload.masked_regions);
      setNotice(
        `Saved privacy review (${decision.replace(/_/g, " ")}) — effective disposition: ${res.payload.privacy_disposition}.`,
      );
      props.onUpdated?.(res.payload);
      return;
    }
    setError(res.message);
  };

  const heading =
    props.label ??
    (props.mode === "reference"
      ? "Reference Image Privacy Clearance"
      : "Evidence Privacy Redaction & Clearance");

  return (
    <section
      aria-label={heading}
      className="space-y-3 rounded-lg border border-slate-200 bg-slate-50/70 p-3.5 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 font-semibold text-slate-900">
          {status?.privacy_disposition === "cleared" ? (
            <ShieldCheck size={16} weight="fill" className="text-emerald-700" aria-hidden="true" />
          ) : (
            <ShieldWarning size={16} weight="fill" className="text-amber-700" aria-hidden="true" />
          )}
          <span>{heading}</span>
        </div>
        {status && (
          <StatusBadge
            tone={dispositionTone(status.privacy_disposition)}
            label={status.privacy_disposition.replace(/_/g, " ")}
          />
        )}
      </div>

      {loading && <p className="text-slate-500">Loading privacy status…</p>}
      {error && <ErrorAlert message={error} />}
      {notice && (
        <p role="status" className="rounded border border-emerald-200 bg-emerald-50 px-2.5 py-1.5 text-emerald-900">
          {notice}
        </p>
      )}

      {status && (
        <>
          <div className="flex flex-wrap gap-x-4 gap-y-1 font-mono text-[11px] text-slate-600">
            <span>src: {status.source_sha256_hex.slice(0, 12)}…</span>
            {status.derived_sha256_hex && <span>drv: {status.derived_sha256_hex.slice(0, 12)}…</span>}
            {status.consent_status !== "not_applicable" && (
              <span>consent: {status.consent_status}</span>
            )}
            {status.cleared_by_user_id && (
              <span>
                reviewer: {status.cleared_by_user_id} ({status.reviewer_role ?? "staff"})
              </span>
            )}
          </div>

          {status.consent_status === "absent" || status.consent_status === "withdrawn" ? (
            <p className="rounded border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-amber-950">
              External processing consent is <strong>{status.consent_status}</strong>. Human redaction is stored locally, and external AI dispatch remains fail-closed until consent is active.
            </p>
          ) : null}

          {/* Oriented private image with live opaque mask preview */}
          <div className="relative mx-auto max-w-md overflow-hidden rounded border border-slate-300 bg-slate-900/5">
            <PrivateImage
              kind={props.mode === "reference" ? "reference" : "evidence"}
              id={status.asset_id}
              privateUrl={status.media_url}
              alt={`${heading} preview for ${status.asset_id}`}
              className="block max-h-56 w-full object-contain"
            />
            {regions.map((reg, idx) => (
              <div
                key={`${idx}-${reg.x_min}-${reg.y_min}`}
                aria-label={`Mask ${idx + 1}: ${reg.reason} (${reg.x_min}, ${reg.y_min} to ${reg.x_max}, ${reg.y_max})`}
                className="pointer-events-none absolute border border-white/70 bg-slate-800/95"
                style={{
                  left: `${reg.x_min * 100}%`,
                  top: `${reg.y_min * 100}%`,
                  width: `${(reg.x_max - reg.x_min) * 100}%`,
                  height: `${(reg.y_max - reg.y_min) * 100}%`,
                }}
              />
            ))}
          </div>

          {regions.length > 0 && (
            <ul className="space-y-1">
              {regions.map((reg, idx) => (
                <li
                  key={`row-${idx}`}
                  className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-200 bg-white px-2.5 py-1 font-mono text-[11px]"
                >
                  <span>
                    #{idx + 1} [{reg.x_min}, {reg.y_min}, {reg.x_max}, {reg.y_max}] · {reg.reason}
                  </span>
                  {!props.readOnly && (
                    <button
                      type="button"
                      onClick={() => setRegions((prev) => prev.filter((_, i) => i !== idx))}
                      className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-rose-700 hover:bg-rose-50"
                      aria-label={`Remove mask ${idx + 1}`}
                    >
                      <Trash size={12} aria-hidden="true" /> Remove
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}

          {!props.readOnly && (
            <div className="space-y-2.5 rounded border border-slate-200 bg-white p-2.5">
              <p className="font-medium text-slate-800">Add opaque redaction rectangle (normalized 0–1)</p>
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
                <label className="space-y-0.5">
                  <span className="text-[10px] text-slate-600">x_min</span>
                  <input
                    type="number"
                    min="0"
                    max="1"
                    step="0.05"
                    value={draftXMin}
                    onChange={(e) => setDraftXMin(e.target.value)}
                    className="w-full rounded border border-slate-300 px-1.5 py-1 font-mono text-xs"
                  />
                </label>
                <label className="space-y-0.5">
                  <span className="text-[10px] text-slate-600">y_min</span>
                  <input
                    type="number"
                    min="0"
                    max="1"
                    step="0.05"
                    value={draftYMin}
                    onChange={(e) => setDraftYMin(e.target.value)}
                    className="w-full rounded border border-slate-300 px-1.5 py-1 font-mono text-xs"
                  />
                </label>
                <label className="space-y-0.5">
                  <span className="text-[10px] text-slate-600">x_max</span>
                  <input
                    type="number"
                    min="0"
                    max="1"
                    step="0.05"
                    value={draftXMax}
                    onChange={(e) => setDraftXMax(e.target.value)}
                    className="w-full rounded border border-slate-300 px-1.5 py-1 font-mono text-xs"
                  />
                </label>
                <label className="space-y-0.5">
                  <span className="text-[10px] text-slate-600">y_max</span>
                  <input
                    type="number"
                    min="0"
                    max="1"
                    step="0.05"
                    value={draftYMax}
                    onChange={(e) => setDraftYMax(e.target.value)}
                    className="w-full rounded border border-slate-300 px-1.5 py-1 font-mono text-xs"
                  />
                </label>
                <label className="space-y-0.5 col-span-2 sm:col-span-1">
                  <span className="text-[10px] text-slate-600">Reason</span>
                  <input
                    type="text"
                    value={draftMaskReason}
                    onChange={(e) => setDraftMaskReason(e.target.value)}
                    className="w-full rounded border border-slate-300 px-1.5 py-1 text-xs"
                  />
                </label>
              </div>
              <button
                type="button"
                onClick={handleAddRegion}
                className="inline-flex min-h-[34px] items-center gap-1 rounded border border-slate-300 bg-slate-50 px-2.5 py-1 font-medium text-slate-800 hover:bg-slate-100"
              >
                <Plus size={13} aria-hidden="true" /> Add Mask Box
              </button>

              <label className="block space-y-1">
                <span className="font-medium text-slate-700">
                  Clearance / withhold reason (required for no-mask clear or manual withhold)
                </span>
                <input
                  type="text"
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  placeholder="e.g., Exterior signage only; no faces or plates visible."
                  className="w-full rounded border border-slate-300 px-2 py-1.5 text-xs text-slate-900"
                />
              </label>

              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleSubmit("clear_with_masks")}
                  className="inline-flex min-h-[36px] items-center rounded bg-slate-800 px-3 py-1 font-medium text-white hover:bg-slate-900 disabled:opacity-50"
                >
                  Clear with Masks
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleSubmit("clear_no_mask")}
                  className="inline-flex min-h-[36px] items-center rounded bg-emerald-700 px-3 py-1 font-medium text-white hover:bg-emerald-800 disabled:opacity-50"
                >
                  Clear (No Sensitive Data)
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleSubmit("withhold_manual")}
                  className="inline-flex min-h-[36px] items-center rounded border border-amber-400 bg-amber-50 px-3 py-1 font-medium text-amber-950 hover:bg-amber-100 disabled:opacity-50"
                >
                  Withhold (Manual Only)
                </button>
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}
