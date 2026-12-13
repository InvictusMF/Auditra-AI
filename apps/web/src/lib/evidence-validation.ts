import {
  ALLOWED_EVIDENCE_EXTENSIONS,
  ALLOWED_EVIDENCE_MIME_TYPES,
  type AllowedMediaType,
} from "./audit-types";

export interface FileLike {
  name: string;
  type: string;
  size: number;
}

export type EvidenceFileValidationResult =
  | { valid: true; mediaType: AllowedMediaType }
  | { valid: false; error: string };

const EXTENSION_TO_MIME: Record<string, AllowedMediaType> = {
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".png": "image/png",
  ".webp": "image/webp",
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
): EvidenceFileValidationResult {
  if (!file) {
    return {
      valid: false,
      error: "Select a photograph before submitting evidence.",
    };
  }

  if (typeof file.size !== "number" || !Number.isFinite(file.size) || file.size <= 0) {
    return {
      valid: false,
      error:
        "The selected file is empty (0 bytes). Choose a valid JPEG, PNG, or WebP photograph.",
    };
  }

  const normalizedMime = file.type.trim().toLowerCase();
  const extension = getLowerExtension(file.name);
  const hasAllowedMime = (ALLOWED_EVIDENCE_MIME_TYPES as readonly string[]).includes(
    normalizedMime,
  );
  const hasAllowedExtension = (ALLOWED_EVIDENCE_EXTENSIONS as readonly string[]).includes(
    extension,
  );

  if (normalizedMime.length > 0 && !hasAllowedMime) {
    return {
      valid: false,
      error: `Unsupported file format (${normalizedMime}). Upload a JPEG (.jpg/.jpeg), PNG (.png), or WebP (.webp) photograph.`,
    };
  }

  if (extension.length > 0 && !hasAllowedExtension) {
    return {
      valid: false,
      error: `Unsupported file extension (${extension}). Upload a JPEG (.jpg/.jpeg), PNG (.png), or WebP (.webp) photograph.`,
    };
  }

  if (normalizedMime.length === 0 && !hasAllowedExtension) {
    return {
      valid: false,
      error:
        "Unrecognized image format. Upload a JPEG (.jpg/.jpeg), PNG (.png), or WebP (.webp) photograph.",
    };
  }

  if (hasAllowedMime && hasAllowedExtension) {
    const mimeFromExtension = EXTENSION_TO_MIME[extension];
    if (mimeFromExtension !== normalizedMime) {
      return {
        valid: false,
        error: `File extension (${extension}) does not match media type (${normalizedMime}). Choose an uncorrupted JPEG, PNG, or WebP image.`,
      };
    }
  }

  const resolvedMediaType: AllowedMediaType = hasAllowedMime
    ? (normalizedMime as AllowedMediaType)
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
  apiBaseUrl: string,
): TrustedUrlValidation {
  const trimmed = rawUrl.trim();
  if (!trimmed) {
    return { valid: false, reason: "Evidence URL is empty." };
  }

  let expectedOrigin: string;
  try {
    expectedOrigin = new URL(apiBaseUrl).origin;
  } catch {
    return { valid: false, reason: "Configured API base URL is invalid." };
  }

  // Reject protocol-relative URLs or unexpected URI schemes before resolving.
  if (
    trimmed.startsWith("//") ||
    /^(javascript|data|vbscript|file):/i.test(trimmed)
  ) {
    return {
      valid: false,
      reason: "Evidence URL uses a disallowed scheme or format.",
    };
  }

  try {
    const resolved = new URL(trimmed, expectedOrigin);
    if (resolved.origin !== expectedOrigin) {
      return {
        valid: false,
        reason: "Evidence URL origin does not match the configured API origin.",
      };
    }
    if (!resolved.pathname.startsWith("/api/v1/evidence/")) {
      return {
        valid: false,
        reason: "Evidence URL path is outside the private evidence route.",
      };
    }
    return {
      valid: true,
      resolvedUrl: resolved.toString(),
    };
  } catch {
    return {
      valid: false,
      reason: "Evidence URL could not be parsed.",
    };
  }
}
