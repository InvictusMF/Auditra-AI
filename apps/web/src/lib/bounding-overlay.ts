import type { BoundingRegionDto } from "./contracts-b2";

export interface RenderedImageRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

export interface PixelBoundingBox {
  left: number;
  top: number;
  width: number;
  height: number;
}

export function isValidBoundingRegion(region: BoundingRegionDto): boolean {
  return (
    Boolean(region.evidence_id.trim()) &&
    Boolean(region.label.trim()) &&
    Number.isFinite(region.x_min) &&
    Number.isFinite(region.y_min) &&
    Number.isFinite(region.x_max) &&
    Number.isFinite(region.y_max) &&
    region.x_min >= 0 &&
    region.x_min < region.x_max &&
    region.x_max <= 1 &&
    region.y_min >= 0 &&
    region.y_min < region.y_max &&
    region.y_max <= 1
  );
}

export function filterValidRegionsForEvidence(
  regions: readonly BoundingRegionDto[],
  activeEvidenceId: string | null | undefined,
): BoundingRegionDto[] {
  if (!activeEvidenceId) {
    return [];
  }
  return regions.filter(
    (r) => r.evidence_id === activeEvidenceId && isValidBoundingRegion(r),
  );
}

export function computeContainImageRect(params: {
  containerWidth: number;
  containerHeight: number;
  naturalWidth: number;
  naturalHeight: number;
}): RenderedImageRect | null {
  const { containerWidth, containerHeight, naturalWidth, naturalHeight } =
    params;
  if (
    !Number.isFinite(containerWidth) ||
    !Number.isFinite(containerHeight) ||
    !Number.isFinite(naturalWidth) ||
    !Number.isFinite(naturalHeight) ||
    containerWidth <= 0 ||
    containerHeight <= 0 ||
    naturalWidth <= 0 ||
    naturalHeight <= 0
  ) {
    return null;
  }

  const scale = Math.min(
    containerWidth / naturalWidth,
    containerHeight / naturalHeight,
  );
  const width = naturalWidth * scale;
  const height = naturalHeight * scale;
  const left = (containerWidth - width) / 2;
  const top = (containerHeight - height) / 2;

  return { left, top, width, height };
}

export function projectRegionToPixels(
  region: BoundingRegionDto,
  rect: RenderedImageRect,
): PixelBoundingBox {
  return {
    left: rect.left + region.x_min * rect.width,
    top: rect.top + region.y_min * rect.height,
    width: (region.x_max - region.x_min) * rect.width,
    height: (region.y_max - region.y_min) * rect.height,
  };
}
