import type { AllowedMediaType } from "./audit-types";

export const MAX_EVIDENCE_BYTES = 10_485_760; // 10 MiB inclusive
export const MAX_SUBMISSION_IMAGES = 20;

export const ALLOWED_B2_UPLOAD_MIME_TYPES = [
  "image/jpeg",
  "image/png",
] as const;

export const ALLOWED_B2_UPLOAD_EXTENSIONS = [
  ".jpg",
  ".jpeg",
  ".png",
] as const;

export type AllowedUploadMediaType = (typeof ALLOWED_B2_UPLOAD_MIME_TYPES)[number];

export interface FileLike {
  name: string;
  type: string;
  size: number;
}

export type EvidenceFileValidationResult =
  | { valid: true; mediaType: AllowedUploadMediaType }
  | { valid: false; error: string };

const EXTENSION_TO_MIME: Record<string, AllowedUploadMediaType> = {
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".png": "image/png",
};

function getLowerExtension(fileName: string): string {
  const trimmed = fileName.trim().toLowerCase();
  const dotIndex = trimmed.lastIndexOf(".");
  if (dotIndex <= 0 || dotIndex === trimmed.length - 1) {
    return "";
  }
  return trimmed.slice(dotIndex);
}

export function validateEvidenceFile(
  file: FileLike | null | undefined,
  options: { maxBytes?: number } = {},
): EvidenceFileValidationResult {
  const maxBytes = options.maxBytes ?? MAX_EVIDENCE_BYTES;

  if (!file) {
    return {
      valid: false,
      error: "Select a JPEG or PNG photograph before uploading.",
    };
  }

  if (
    typeof file.size !== "number" ||
    !Number.isFinite(file.size) ||
    file.size <= 0
  ) {
    return {
      valid: false,
      error:
        "The selected file is empty (0 bytes). Choose a valid JPEG (.jpg/.jpeg) or PNG (.png) photograph.",
    };
  }

  if (file.size > maxBytes) {
    return {
      valid: false,
      error: `File size (${formatByteSize(file.size)}) exceeds the 10 MiB (${MAX_EVIDENCE_BYTES.toLocaleString()} bytes) limit per image.`,
    };
  }

  const normalizedMime = file.type.trim().toLowerCase();
  const extension = getLowerExtension(file.name);
  const hasAllowedMime = (
    ALLOWED_B2_UPLOAD_MIME_TYPES as readonly string[]
  ).includes(normalizedMime);
  const hasAllowedExtension = (
    ALLOWED_B2_UPLOAD_EXTENSIONS as readonly string[]
  ).includes(extension);

  if (normalizedMime.length > 0 && !hasAllowedMime) {
    return {
      valid: false,
      error: `Unsupported file format (${normalizedMime}). New uploads must be JPEG (.jpg/.jpeg) or PNG (.png).`,
    };
  }

  if (extension.length > 0 && !hasAllowedExtension) {
    return {
      valid: false,
      error: `Unsupported file extension (${extension}). Upload a JPEG (.jpg/.jpeg) or PNG (.png) photograph.`,
    };
  }

  if (normalizedMime.length === 0 && !hasAllowedExtension) {
    return {
      valid: false,
      error:
        "Unrecognized image format. Upload a JPEG (.jpg/.jpeg) or PNG (.png) photograph.",
    };
  }

  if (hasAllowedMime && hasAllowedExtension) {
    const mimeFromExtension = EXTENSION_TO_MIME[extension];
    if (mimeFromExtension !== normalizedMime) {
      return {
        valid: false,
        error: `File extension (${extension}) does not match media type (${normalizedMime}). Choose an uncorrupted JPEG or PNG image.`,
      };
    }
  }

  const resolvedMediaType: AllowedUploadMediaType = hasAllowedMime
    ? (normalizedMime as AllowedUploadMediaType)
    : EXTENSION_TO_MIME[extension];

  return {
    valid: true,
    mediaType: resolvedMediaType,
  };
}

export function formatByteSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) {
    return "0 B";
  }
  if (bytes < 1024) {
    return `${Math.round(bytes)} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export type TrustedUrlValidation =
  | { valid: true; resolvedUrl: string }
  | { valid: false; reason: string };

export function isTrustedEvidenceUrl(
  rawUrl: string,
  originBaseUrl?: string,
): TrustedUrlValidation {
  const trimmed = rawUrl.trim();
  if (!trimmed) {
    return { valid: false, reason: "Media URL is empty." };
  }

  if (
    trimmed.startsWith("//") ||
    /^(javascript|data|vbscript|file):/i.test(trimmed)
  ) {
    return {
      valid: false,
      reason: "Media URL uses a disallowed scheme or format.",
    };
  }

  const baseOrigin =
    originBaseUrl ??
    (typeof window !== "undefined" ? window.location.origin : "http://localhost:3000");

  let expectedOrigin: string;
  try {
    expectedOrigin = new URL(baseOrigin).origin;
  } catch {
    return { valid: false, reason: "Configured origin URL is invalid." };
  }

  try {
    const resolved = new URL(trimmed, expectedOrigin);
    if (resolved.origin !== expectedOrigin) {
      return {
        valid: false,
        reason: "Media URL origin does not match the current app origin.",
      };
    }

    const pathname = resolved.pathname;
    if (
      pathname.startsWith("/api/proxy/api/v1/evidence/") ||
      pathname.startsWith("/api/proxy/api/v1/reference-images/")
    ) {
      return {
        valid: true,
        resolvedUrl: resolved.toString(),
      };
    }

    if (
      pathname.startsWith("/api/v1/evidence/") ||
      pathname.startsWith("/api/v1/reference-images/")
    ) {
      return {
        valid: true,
        resolvedUrl: `${expectedOrigin}/api/proxy${pathname}${resolved.search}`,
      };
    }

    return {
      valid: false,
      reason: "Media URL path is outside private evidence and reference routes.",
    };
  } catch {
    return {
      valid: false,
      reason: "Media URL could not be parsed.",
    };
  }
}

export function isSupportedDisplayMediaType(
  mimeType: string,
): mimeType is AllowedMediaType {
  return (
    mimeType === "image/jpeg" ||
    mimeType === "image/png" ||
    mimeType === "image/webp"
  );
}
