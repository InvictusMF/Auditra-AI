import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  MAX_EVIDENCE_BYTES,
  MAX_SUBMISSION_IMAGES,
  formatByteSize,
  isTrustedEvidenceUrl,
  validateEvidenceFile,
} from "../src/lib/evidence-validation";

describe("Batch 2 validateEvidenceFile (JPEG/PNG only, 10 MiB limit)", () => {
  it("accepts JPEG (.jpg and .jpeg) and PNG (.png) up to exact 10,485,760 byte limit", () => {
    const jpg = validateEvidenceFile({
      name: "counter.jpg",
      type: "image/jpeg",
      size: 1024,
    });
    assert.deepEqual(jpg, { valid: true, mediaType: "image/jpeg" });

    const jpeg = validateEvidenceFile({
      name: "COUNTER.JPEG",
      type: "image/jpeg",
      size: MAX_EVIDENCE_BYTES,
    });
    assert.deepEqual(jpeg, { valid: true, mediaType: "image/jpeg" });

    const png = validateEvidenceFile({
      name: "counter.png",
      type: "image/png",
      size: 4096,
    });
    assert.deepEqual(png, { valid: true, mediaType: "image/png" });

    assert.equal(MAX_EVIDENCE_BYTES, 10_485_760);
    assert.equal(MAX_SUBMISSION_IMAGES, 20);
  });

  it("rejects 1 byte over 10,485,760 bytes and rejects WebP for new Batch 2 uploads", () => {
    const overLimit = validateEvidenceFile({
      name: "oversized.jpg",
      type: "image/jpeg",
      size: MAX_EVIDENCE_BYTES + 1,
    });
    assert.equal(overLimit.valid, false);
    if (!overLimit.valid) {
      assert.ok(overLimit.error.includes("10"));
    }

    const webp = validateEvidenceFile({
      name: "legacy.webp",
      type: "image/webp",
      size: 4096,
    });
    assert.equal(webp.valid, false);

    const webpNoMime = validateEvidenceFile({
      name: "legacy.webp",
      type: "",
      size: 4096,
    });
    assert.equal(webpNoMime.valid, false);
  });

  it("accepts allowed JPEG/PNG extension when OS omits MIME type and rejects empty/mismatched files", () => {
    const noMimePng = validateEvidenceFile({
      name: "counter.png",
      type: "",
      size: 512,
    });
    assert.deepEqual(noMimePng, { valid: true, mediaType: "image/png" });

    const empty = validateEvidenceFile({
      name: "counter.jpg",
      type: "image/jpeg",
      size: 0,
    });
    assert.equal(empty.valid, false);

    const mismatched = validateEvidenceFile({
      name: "fake.png",
      type: "image/jpeg",
      size: 1024,
    });
    assert.equal(mismatched.valid, false);
  });
});

describe("formatByteSize and isTrustedEvidenceUrl", () => {
  it("formats bytes cleanly", () => {
    assert.equal(formatByteSize(512), "512 B");
    assert.equal(formatByteSize(2048), "2.0 KB");
    assert.equal(formatByteSize(1024 * 1024 * 1.5), "1.50 MB");
  });

  it("maps private evidence and reference-image paths cleanly via /api/proxy and rejects untrusted origins", () => {
    assert.deepEqual(
      isTrustedEvidenceUrl(
        "/api/v1/evidence/ev_01/file",
        "http://localhost:3000",
      ),
      {
        valid: true,
        resolvedUrl: "http://localhost:3000/api/proxy/api/v1/evidence/ev_01/file",
      },
    );

    assert.deepEqual(
      isTrustedEvidenceUrl(
        "/api/v1/reference-images/ref_01/file",
        "http://localhost:3000",
      ),
      {
        valid: true,
        resolvedUrl:
          "http://localhost:3000/api/proxy/api/v1/reference-images/ref_01/file",
      },
    );

    assert.equal(
      isTrustedEvidenceUrl(
        "https://evil.example.com/api/v1/evidence/ev_01/file",
        "http://localhost:3000",
      ).valid,
      false,
    );

    assert.equal(
      isTrustedEvidenceUrl(
        "javascript:alert(1)",
        "http://localhost:3000",
      ).valid,
      false,
    );

    assert.equal(
      isTrustedEvidenceUrl(
        "/static/uploads/ev_01.jpg",
        "http://localhost:3000",
      ).valid,
      false,
    );
  });
});
