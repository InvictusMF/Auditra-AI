"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  ArrowCounterClockwise,
  ArrowSquareOut,
  Camera,
  CheckCircle,
  Info,
  WarningCircle,
} from "@phosphor-icons/react";
import {
  BATCH_1_AUDIT_ID,
  BATCH_1_DEV_DEALER_USER_ID,
  BATCH_1_OUTLET_ID,
  BATCH_1_REQUIRED_PHOTO_INSTRUCTION,
  BATCH_1_RULE_ID,
  validateBatch1AuditScope,
  type AssignedAudit,
  type AuditRule,
  type UploadedEvidence,
} from "@/lib/audit-types";
import { getAudit, uploadEvidence } from "@/lib/api";
import { formatByteSize } from "@/lib/evidence-validation";
import { AuditSummary } from "./AuditSummary";
import { ProcessingStatusBadge } from "./AnalysisStatus";
import { EvidencePreview } from "./EvidencePreview";
import { EvidenceUploader } from "./EvidenceUploader";

type AuditLoadState =
  | { kind: "loading" }
  | { kind: "error"; message: string; detail: string | null }
  | { kind: "ready"; audit: AssignedAudit; rule: AuditRule };

type UploadState =
  | { kind: "idle" }
  | { kind: "submitting" }
  | { kind: "success"; receipt: UploadedEvidence }
  | { kind: "error"; message: string; detail: string | null };

export function DealerSubmissionClient() {
  const [auditState, setAuditState] = useState<AuditLoadState>({ kind: "loading" });
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [isUnreadableImage, setIsUnreadableImage] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [uploadState, setUploadState] = useState<UploadState>({ kind: "idle" });

  const isSubmittingRef = useRef(false);
  const auditGenerationRef = useRef(0);
  const previewUrlRef = useRef<string | null>(null);

  const revokeCurrentPreviewUrl = useCallback(() => {
    if (previewUrlRef.current) {
      URL.revokeObjectURL(previewUrlRef.current);
      previewUrlRef.current = null;
    }
  }, []);

  useEffect(() => {
    return () => {
      revokeCurrentPreviewUrl();
    };
  }, [revokeCurrentPreviewUrl]);

  const loadAudit = useCallback(async () => {
    const generation = ++auditGenerationRef.current;
    setAuditState({ kind: "loading" });

    const result = await getAudit(BATCH_1_AUDIT_ID, {
      userId: BATCH_1_DEV_DEALER_USER_ID,
    });
    if (generation !== auditGenerationRef.current) {
      return;
    }

    if (result.kind !== "ok") {
      setAuditState({
        kind: "error",
        message: result.message,
        detail: result.kind === "http_error" ? result.detail : null,
      });
      return;
    }

    const scopeCheck = validateBatch1AuditScope(
      result.payload,
      BATCH_1_AUDIT_ID,
      BATCH_1_OUTLET_ID,
      BATCH_1_RULE_ID,
    );
    if (!scopeCheck.ok) {
      setAuditState({
        kind: "error",
        message: scopeCheck.reason,
        detail: null,
      });
      return;
    }

    setAuditState({
      kind: "ready",
      audit: result.payload,
      rule: scopeCheck.rule,
    });
  }, []);

  useEffect(() => {
    void loadAudit();
  }, [loadAudit]);

  const assignSelectedFile = useCallback(
    (file: File) => {
      if (isSubmittingRef.current) {
        return;
      }
      revokeCurrentPreviewUrl();
      const nextUrl = URL.createObjectURL(file);
      previewUrlRef.current = nextUrl;
      setSelectedFile(file);
      setPreviewUrl(nextUrl);
      setIsUnreadableImage(false);
      setValidationError(null);
      setUploadState({ kind: "idle" });
    },
    [revokeCurrentPreviewUrl],
  );

  const clearSelectedFile = useCallback(() => {
    if (isSubmittingRef.current) {
      return;
    }
    revokeCurrentPreviewUrl();
    setSelectedFile(null);
    setPreviewUrl(null);
    setIsUnreadableImage(false);
    setValidationError(null);
    setUploadState({ kind: "idle" });
  }, [revokeCurrentPreviewUrl]);

  const handleSubmit = useCallback(async () => {
    if (
      isSubmittingRef.current ||
      auditState.kind !== "ready" ||
      !selectedFile ||
      isUnreadableImage
    ) {
      return;
    }

    isSubmittingRef.current = true;
    setUploadState({ kind: "submitting" });
    setValidationError(null);

    try {
      const result = await uploadEvidence({
        auditId: auditState.audit.audit_id,
        ruleId: auditState.rule.rule_id,
        file: selectedFile,
        userId: BATCH_1_DEV_DEALER_USER_ID,
      });

      if (result.kind === "ok") {
        setUploadState({ kind: "success", receipt: result.payload });
        return;
      }

      setUploadState({
        kind: "error",
        message: result.message,
        detail: result.kind === "http_error" ? result.detail : null,
      });
    } finally {
      isSubmittingRef.current = false;
    }
  }, [auditState, isUnreadableImage, selectedFile]);

  const handleSubmitAnother = useCallback(() => {
    clearSelectedFile();
  }, [clearSelectedFile]);

  return (
    <div className="space-y-6">
      {auditState.kind === "loading" && (
        <section
          aria-label="Loading audit details"
          aria-busy="true"
          className="space-y-4 rounded-lg border border-slate-200 bg-white p-6 shadow-xs"
        >
          <div className="h-5 w-64 animate-pulse rounded bg-slate-200" />
          <div className="h-4 w-48 animate-pulse rounded bg-slate-100" />
          <div className="grid grid-cols-1 gap-4 pt-2 sm:grid-cols-2 lg:grid-cols-4">
            <div className="h-10 animate-pulse rounded bg-slate-100" />
            <div className="h-10 animate-pulse rounded bg-slate-100" />
            <div className="h-10 animate-pulse rounded bg-slate-100" />
            <div className="h-10 animate-pulse rounded bg-slate-100" />
          </div>
        </section>
      )}

      {auditState.kind === "error" && (
        <section
          role="alert"
          className="rounded-lg border border-rose-200 bg-white p-6 shadow-xs"
        >
          <div className="flex items-start gap-3">
            <WarningCircle
              size={22}
              weight="bold"
              aria-hidden="true"
              className="mt-0.5 shrink-0 text-rose-700"
            />
            <div className="space-y-2">
              <h2 className="text-base font-semibold text-slate-900">
                Unable to load assigned audit
              </h2>
              <p className="text-sm text-slate-700">{auditState.message}</p>
              {auditState.detail && (
                <p className="text-xs text-rose-800">{auditState.detail}</p>
              )}
              <div className="pt-2">
                <button
                  type="button"
                  onClick={() => void loadAudit()}
                  className="inline-flex min-h-[38px] items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
                >
                  <ArrowCounterClockwise size={16} weight="bold" aria-hidden="true" />
                  <span>Retry loading audit</span>
                </button>
              </div>
            </div>
          </div>
        </section>
      )}

      {auditState.kind === "ready" && (
        <>
          <AuditSummary audit={auditState.audit} rule={auditState.rule} />

          <section
            aria-labelledby="photo-instructions-heading"
            className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs"
          >
            <div className="flex items-start gap-3">
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md border border-blue-200 bg-blue-50 text-blue-700">
                <Camera size={18} weight="bold" aria-hidden="true" />
              </span>
              <div className="space-y-2">
                <h2
                  id="photo-instructions-heading"
                  className="text-base font-semibold text-slate-900"
                >
                  Photograph Instructions
                </h2>
                <p className="text-sm font-medium text-slate-900">
                  {BATCH_1_REQUIRED_PHOTO_INSTRUCTION}
                </p>
                <ul className="grid grid-cols-1 gap-1.5 text-sm text-slate-600 sm:grid-cols-2">
                  <li>Keep the entire checkout counter visible.</li>
                  <li>Include the customer approach area.</li>
                  <li>Ensure the photograph is clear and well lit.</li>
                  <li>Avoid cropped or blurred photographs.</li>
                </ul>
              </div>
            </div>
          </section>

          <section
            aria-labelledby="evidence-submission-heading"
            className="space-y-4 rounded-lg border border-slate-200 bg-white p-5 shadow-xs sm:p-6"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2
                id="evidence-submission-heading"
                className="text-base font-semibold text-slate-900"
              >
                Counter Evidence Photograph
              </h2>
              <span className="font-mono text-xs text-slate-500">
                POST /api/v1/audits/{auditState.audit.audit_id}/rules/
                {auditState.rule.rule_id}/evidence
              </span>
            </div>

            {uploadState.kind === "success" ? (
              <div className="space-y-5">
                <div
                  role="status"
                  aria-live="polite"
                  className="rounded-lg border border-emerald-200 bg-emerald-50/60 p-5"
                >
                  <div className="flex items-start gap-3">
                    <CheckCircle
                      size={22}
                      weight="bold"
                      aria-hidden="true"
                      className="mt-0.5 shrink-0 text-emerald-700"
                    />
                    <div className="space-y-1.5">
                      <h3 className="text-base font-semibold text-slate-900">
                        Photo uploaded successfully
                      </h3>
                      <p className="text-sm text-slate-700">
                        Photo uploaded successfully. You can check its analysis status
                        in Auditor Review.
                      </p>
                    </div>
                  </div>

                  <dl className="mt-4 grid grid-cols-1 gap-3 border-t border-emerald-200/80 pt-4 text-sm sm:grid-cols-2 lg:grid-cols-4">
                    <div className="space-y-0.5">
                      <dt className="text-xs font-medium text-slate-600">
                        Evidence ID
                      </dt>
                      <dd className="break-all font-mono text-xs font-semibold text-slate-900">
                        {uploadState.receipt.evidence_id}
                      </dd>
                    </div>
                    <div className="space-y-1">
                      <dt className="text-xs font-medium text-slate-600">
                        Initial Analysis State
                      </dt>
                      <dd>
                        <ProcessingStatusBadge
                          status={uploadState.receipt.processing_status}
                        />
                      </dd>
                    </div>
                    <div className="space-y-0.5">
                      <dt className="text-xs font-medium text-slate-600">
                        Media & Size
                      </dt>
                      <dd className="font-mono text-xs text-slate-800 tabular-nums">
                        {uploadState.receipt.media_type} ·{" "}
                        {formatByteSize(uploadState.receipt.byte_size)}
                      </dd>
                    </div>
                    <div className="space-y-0.5">
                      <dt className="text-xs font-medium text-slate-600">
                        Private Retrieval Path
                      </dt>
                      <dd className="break-all font-mono text-xs text-slate-700">
                        {uploadState.receipt.private_url}
                      </dd>
                    </div>
                  </dl>
                </div>

                <div className="flex flex-wrap items-center gap-3">
                  <Link
                    href="/auditor"
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex min-h-[40px] items-center justify-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white shadow-xs transition-colors hover:bg-blue-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
                  >
                    <span>Open Auditor Review in new tab</span>
                    <ArrowSquareOut size={16} weight="bold" aria-hidden="true" />
                  </Link>

                  <button
                    type="button"
                    onClick={handleSubmitAnother}
                    className="inline-flex min-h-[40px] items-center justify-center gap-2 rounded-md border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 transition-colors hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
                  >
                    <span>Submit another photograph</span>
                  </button>
                </div>
              </div>
            ) : (
              <>
                {uploadState.kind === "error" && (
                  <div
                    role="alert"
                    className="rounded-md border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
                  >
                    <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                      <div className="flex items-start gap-2.5">
                        <WarningCircle
                          size={18}
                          weight="bold"
                          aria-hidden="true"
                          className="mt-0.5 shrink-0 text-rose-700"
                        />
                        <div className="space-y-1">
                          <p className="font-medium text-rose-900">
                            {uploadState.message}
                          </p>
                          {uploadState.detail && (
                            <p className="text-xs text-rose-800">
                              {uploadState.detail}
                            </p>
                          )}
                          <p className="text-xs text-rose-700">
                            Your selected photograph is preserved below so you can
                            retry without re-selecting it.
                          </p>
                        </div>
                      </div>

                      {selectedFile && !isUnreadableImage && (
                        <button
                          type="button"
                          disabled={uploadState.kind !== "error"}
                          onClick={() => void handleSubmit()}
                          className="inline-flex min-h-[36px] shrink-0 items-center gap-1.5 rounded-md border border-rose-300 bg-white px-3 py-1.5 text-xs font-semibold text-rose-800 transition-colors hover:bg-rose-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
                        >
                          <ArrowCounterClockwise
                            size={14}
                            weight="bold"
                            aria-hidden="true"
                          />
                          <span>Retry upload</span>
                        </button>
                      )}
                    </div>
                  </div>
                )}

                {selectedFile && previewUrl ? (
                  <EvidencePreview
                    file={selectedFile}
                    previewUrl={previewUrl}
                    isSubmitting={uploadState.kind === "submitting"}
                    isUnreadable={isUnreadableImage}
                    onImageDecodeOk={() => setIsUnreadableImage(false)}
                    onImageDecodeError={() => setIsUnreadableImage(true)}
                    onReplaceFile={assignSelectedFile}
                    onValidationError={(msg) => setValidationError(msg)}
                    onRemove={clearSelectedFile}
                    onSubmit={() => void handleSubmit()}
                  />
                ) : (
                  <EvidenceUploader
                    disabled={uploadState.kind === "submitting"}
                    onFileValidated={assignSelectedFile}
                    validationError={validationError}
                    onValidationError={setValidationError}
                  />
                )}

                {validationError && selectedFile && (
                  <div
                    role="alert"
                    className="flex items-start gap-2.5 rounded-md border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
                  >
                    <WarningCircle
                      size={18}
                      weight="bold"
                      aria-hidden="true"
                      className="mt-0.5 shrink-0 text-rose-700"
                    />
                    <span>{validationError}</span>
                  </div>
                )}
              </>
            )}

            <div className="flex items-start gap-2 rounded-md border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs text-slate-600">
              <Info
                size={15}
                weight="bold"
                aria-hidden="true"
                className="mt-0.5 shrink-0 text-slate-500"
              />
              <span>
                Uploaded evidence is stored privately and evaluated by AI on an
                advisory basis only. Final compliance judgment belongs to the
                human auditor.
              </span>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
