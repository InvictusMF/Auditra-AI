import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  computeContainImageRect,
  filterValidRegionsForEvidence,
  projectRegionToPixels,
} from "../src/lib/bounding-overlay";

describe("Bounding overlay geometry and region filtering", () => {
  it("computes object-contain rendered rectangle excluding letterboxing", () => {
    // 16:9 image (1600x900) inside square 500x500 container -> width=500, height=281.25, top=109.375
    const wideInSquare = computeContainImageRect({
      containerWidth: 500,
      containerHeight: 500,
      naturalWidth: 1600,
      naturalHeight: 900,
    });
    assert.ok(wideInSquare);
    assert.equal(wideInSquare.left, 0);
    assert.equal(wideInSquare.width, 500);
    assert.ok(Math.abs(wideInSquare.height - 281.25) < 0.01);
    assert.ok(Math.abs(wideInSquare.top - 109.375) < 0.01);

    // Portrait 3:4 image (900x1200) inside wide 800x400 container -> height=400, width=300, left=250
    const tallInWide = computeContainImageRect({
      containerWidth: 800,
      containerHeight: 400,
      naturalWidth: 900,
      naturalHeight: 1200,
    });
    assert.ok(tallInWide);
    assert.equal(tallInWide.top, 0);
    assert.equal(tallInWide.height, 400);
    assert.equal(tallInWide.width, 300);
    assert.equal(tallInWide.left, 250);

    // Degenerate zero dimensions return null
    assert.equal(
      computeContainImageRect({
        containerWidth: 0,
        containerHeight: 400,
        naturalWidth: 900,
        naturalHeight: 1200,
      }),
      null,
    );
  });

  it("projects normalized [0,1] region coordinates onto rendered photo rect", () => {
    const rect = { left: 250, top: 0, width: 300, height: 400 };
    const px = projectRegionToPixels(
      {
        evidence_id: "ev_1",
        label: "Boxes",
        x_min: 0.1,
        y_min: 0.25,
        x_max: 0.6,
        y_max: 0.75,
      },
      rect,
    );
    assert.equal(px.left, 280);
    assert.equal(px.top, 100);
    assert.equal(px.width, 150);
    assert.equal(px.height, 200);
  });

  it("filters out inverted, NaN, out-of-bounds, and mismatched-evidence regions", () => {
    const valid = filterValidRegionsForEvidence(
      [
        {
          evidence_id: "ev_active",
          label: "Keep",
          x_min: 0.1,
          y_min: 0.2,
          x_max: 0.5,
          y_max: 0.8,
        },
        {
          evidence_id: "ev_other",
          label: "Wrong photo",
          x_min: 0.1,
          y_min: 0.2,
          x_max: 0.5,
          y_max: 0.8,
        },
        {
          evidence_id: "ev_active",
          label: "NaN",
          x_min: Number.NaN,
          y_min: 0.2,
          x_max: 0.5,
          y_max: 0.8,
        },
        {
          evidence_id: "ev_active",
          label: "Inverted Y",
          x_min: 0.1,
          y_min: 0.9,
          x_max: 0.5,
          y_max: 0.4,
        },
        {
          evidence_id: "ev_active",
          label: "Out of bounds",
          x_min: -0.05,
          y_min: 0.1,
          x_max: 0.5,
          y_max: 0.5,
        },
      ],
      "ev_active",
    );

    assert.equal(valid.length, 1);
    assert.equal(valid[0].label, "Keep");
  });
});
