# Batch 2 Pilot Dataset Acquisition Plan (`batch2_pilot`)

This document specifies the acquisition, scene-isolation, and dual-annotation plan for the **75 additional real or physically staged dealership photographs** needed to complete the Batch 2 pilot evaluation dataset alongside the **6 existing synthetic development seed images** (**81 total photographs**).

> **Important Distinction — Planned Slots vs. Collected Assets:**
> All 75 slots below currently have `acquisition_status: needed`. None of these photographs have been captured yet, no expected outcomes are pre-assigned as verified ground truth, and **no empty placeholder files or uncollected rows** have been added to [`manifest.json`](manifest.json).

---

## 1. Current Dataset Audit & Target Summary

| Inspection Rule (`rule_id`) | Existing Synthetic (`dev`) | Existing (`held_out`) | Planned Additional (`dev`) | Planned Additional (`held_out`) | Total Planned Additional | Final Target (`Existing + Additional`) |
|---|---:|---:|---:|---:|---:|---:|
| `rule_counter_unobstructed` | 6 | 0 | 8 | 8 | 16 | 22 |
| `rule_promo_signage_visible` | 0 | 0 | 6 | 6 | 12 | 12 |
| `rule_product_display_organized` | 0 | 0 | 6 | 6 | 12 | 12 |
| `rule_promotional_material_present` | 0 | 0 | 6 | 6 | 12 | 12 |
| `rule_inspection_area_clean` | 0 *(+1 multi-rule case)* | 0 | 5 | 6 | 11 | 11 |
| `rule_reference_display_match` | 0 | 0 | 6 | 6 | 12 | 12 |
| **Total Unique Photographs** | **6** | **0** | **37** | **38** | **75** | **81** |

- **Unique photographs vs. rule annotations:** Each physical photograph has one primary `Batch2ImageRecord` (`images[]` in `manifest.json`), while `Batch2EvaluationCase` (`test_cases[]`) allows one photograph to evaluate multiple applicable rules (currently `b2_img_counter_01_clear` supports both `b2_dev_counter_clear` and `b2_dev_hygiene_clear_multirule`). Rule-annotation counts and unique photograph counts are tracked separately.
- **Reference baselines:** Slots for `rule_reference_display_match` (`6 dev` + `6 held_out`) require split-local approved baseline reference photographs stored under `reference_images[]` in `manifest.json` (`Batch2ReferenceImage`), separate from the 75 evaluation evidence slots.

---

## 2. Dataset Integrity & Security Rules

1. **Strict split isolation by outlet and scene:** No `outlet_id` or `scene_id` may appear in both `dev/` and `held_out/` (`load_batch2_manifest()` enforces zero overlap).
2. **Grouped sequences remain together:** Every before/after correction pair, stress-variant sequence, multi-angle scene capture, and reference baseline must remain in the exact same split (`dev` or `held_out`).
3. **Duplicate photographs explicitly tracked:** Duplicate image pairs (`dup_*`) test idempotency and multi-evidence handling; they are explicitly labeled via `related_image_ids` / `scenario_tags: ["duplicate"]` and **never** counted as independent outlet/scene diversity.
4. **Pseudonymous identifiers & zero PII:** All `scene_id` and `outlet_id` values must use pseudonymous codes (`outlet_dev_a1`, `outlet_ho_x1`, etc.). Photos must contain zero faces, customer PII, license plates, receipts, or confidential dealer financials.
5. **Verified provenance, permission & licensing:** Only permitted, non-sensitive real or physically staged dealership/retail photographs may fill these slots (no AI-generated substitutes, no unlicensed web scrapes). Every collected photo must document exact provenance, written venue/capture permission, and license.
6. **Expected outcomes recorded only after annotation:** The target scenario column describes capture intent only; `expected_outcome` in `manifest.json` must be populated strictly after independent human annotation (single/verified in `dev`, reconciled dual annotation in `held_out`).
7. **Held-out isolation from tuning:** `held_out/` photographs and labels must never be used to iterate on `prompts.py`, thresholds in `quality.py`, or model selection heuristics.
8. **No fabrication:** Do not fabricate photographs, annotators, timestamps, permissions, or evaluation metrics.

---

## 3. Planned 75 Image Acquisition Slots

*(Status for all 75 rows below: **`needed`**; Expected outcome: **`TBD — establish after annotation`**; Provenance target: **`Real or physically staged dealership photography (non-sensitive)`**; Permission/license: **`Pending venue permission & release`**.)*

### 3.1 `rule_counter_unobstructed` — 16 Slots (`8 dev` + `8 held_out`)

**Required evidence view:** Full checkout counter and unobstructed customer approach captured in one frame.

| Planned Image ID | Split | Scene / Outlet Group | Required Visual Scenario | Grouping / Related IDs | Expected Outcome | Provenance & License | Status |
|---|---|---|---|---|---|---|---|
| `acq_dev_cnt_01` | `dev` | `scene_dev_c01` / `outlet_dev_01` | Compliant real counter & wide clear floor approach | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_cnt_02` | `dev` | `scene_dev_c02` / `outlet_dev_02` | Non-compliant counter with stacked delivery cartons | `pair_dev_cnt_02` (`before`) | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_cnt_03` | `dev` | `scene_dev_c02` / `outlet_dev_02` | Corrected counter after cartons removed (same angle) | `pair_dev_cnt_02` (`after`: `acq_dev_cnt_02`) | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_cnt_04` | `dev` | `scene_dev_c03` / `outlet_dev_03` | Non-compliant loose power cables across customer path | `multi_rule:rule_inspection_area_clean` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_cnt_05` | `dev` | `scene_dev_c03` / `outlet_dev_03` | Overexposed glare obscuring counter edge & floor | `related:acq_dev_cnt_04` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_cnt_06` | `dev` | `scene_dev_c04` / `outlet_dev_04` | Ambiguous counter-side basket placement (borderline path) | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_cnt_07` | `dev` | `scene_dev_c04` / `outlet_dev_04` | Duplicate file capture of `acq_dev_cnt_06` submission | `dup_dev_cnt_06` (`acq_dev_cnt_06`) | TBD (annotate after capture) | Real/staged duplicate test; release pending | `needed` |
| `acq_dev_cnt_08` | `dev` | `scene_dev_c05` / `outlet_dev_05` | Missing required wide counter view (facing side wall only) | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_cnt_01` | `held_out` | `scene_ho_c01` / `outlet_ho_01` | Compliant real dealership counter & approach | `multi_rule:rule_inspection_area_clean` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_cnt_02` | `held_out` | `scene_ho_c02` / `outlet_ho_02` | Non-compliant counter blocked by floor standee (`before`) | `pair_ho_cnt_02` (`before`) | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_cnt_03` | `held_out` | `scene_ho_c02` / `outlet_ho_02` | Corrected counter with standee relocated (`after`) | `pair_ho_cnt_02` (`after`: `acq_ho_cnt_02`) | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_cnt_04` | `held_out` | `scene_ho_c03` / `outlet_ho_03` | Cropped photograph cutting off customer floor approach | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_cnt_05` | `held_out` | `scene_ho_c04` / `outlet_ho_04` | Motion-blurred handheld capture of occupied counter | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_cnt_06` | `held_out` | `scene_ho_c04` / `outlet_ho_04` | Duplicate submission of counter photo (`acq_ho_cnt_05`) | `dup_ho_cnt_05` (`acq_ho_cnt_05`) | TBD (dual annotation required) | Real/staged duplicate test; release pending | `needed` |
| `acq_ho_cnt_07` | `held_out` | `scene_ho_c05` / `outlet_ho_05` | Low-light counter capture under dimmed aisle fixtures | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_cnt_08` | `held_out` | `scene_ho_c06` / `outlet_ho_06` | Ambiguous reflective glare beside counter base | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |

### 3.2 `rule_promo_signage_visible` — 12 Slots (`6 dev` + `6 held_out`)

**Required evidence view:** Full view of the designated promotional signage wall or display zone.

| Planned Image ID | Split | Scene / Outlet Group | Required Visual Scenario | Grouping / Related IDs | Expected Outcome | Provenance & License | Status |
|---|---|---|---|---|---|---|---|
| `acq_dev_sig_01` | `dev` | `scene_dev_s01` / `outlet_dev_01` | Compliant upright, legible wall signage | `multi_rule:rule_promotional_material_present` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_sig_02` | `dev` | `scene_dev_s02` / `outlet_dev_02` | Non-compliant completely absent signage on bare wall (`before`) | `pair_dev_sig_02` (`before`) | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_sig_03` | `dev` | `scene_dev_s02` / `outlet_dev_02` | Corrected installed promotional banner on same wall (`after`) | `pair_dev_sig_02` (`after`: `acq_dev_sig_02`) | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_sig_04` | `dev` | `scene_dev_s03` / `outlet_dev_03` | Non-compliant visibly torn/fallen signage on wall | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_sig_05` | `dev` | `scene_dev_s04` / `outlet_dev_04` | Overexposed window glare washing out signage text | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_sig_06` | `dev` | `scene_dev_s05` / `outlet_dev_05` | Partially cropped signage framing cutting half the banner | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_sig_01` | `held_out` | `scene_ho_s01` / `outlet_ho_01` | Compliant legible campaign wall signage | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_sig_02` | `held_out` | `scene_ho_s02` / `outlet_ho_02` | Non-compliant missing signage in designated wall slot | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_sig_03` | `held_out` | `scene_ho_s03` / `outlet_ho_03` | Non-compliant signage blocked/occluded by tall rack | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_sig_04` | `held_out` | `scene_ho_s04` / `outlet_ho_04` | Blurred capture where headline visibility is unclear | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_sig_05` | `held_out` | `scene_ho_s05` / `outlet_ho_05` | Missing view showing unrelated ceiling instead of wall | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_sig_06` | `held_out` | `scene_ho_s06` / `outlet_ho_06` | Ambiguous angled shot with partial occlusion | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |

### 3.3 `rule_product_display_organized` — 12 Slots (`6 dev` + `6 held_out`)

**Required evidence view:** Wide front-facing view of the full product display table or shelving bay.

| Planned Image ID | Split | Scene / Outlet Group | Required Visual Scenario | Grouping / Related IDs | Expected Outcome | Provenance & License | Status |
|---|---|---|---|---|---|---|---|
| `acq_dev_dsp_01` | `dev` | `scene_dev_d01` / `outlet_dev_01` | Compliant aligned demo units and clean security tethers | `multi_rule:rule_inspection_area_clean` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_dsp_02` | `dev` | `scene_dev_d02` / `outlet_dev_02` | Non-compliant disheveled display & tangled cables (`before`) | `pair_dev_dsp_02` (`before`) | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_dsp_03` | `dev` | `scene_dev_d02` / `outlet_dev_02` | Corrected organized display table after reset (`after`) | `pair_dev_dsp_02` (`after`: `acq_dev_dsp_02`) | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_dsp_04` | `dev` | `scene_dev_d03` / `outlet_dev_03` | Motion-blurred wide shelf view masking spacing | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_dsp_05` | `dev` | `scene_dev_d04` / `outlet_dev_04` | Cropped table edge omitting half the product bay | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_dsp_06` | `dev` | `scene_dev_d05` / `outlet_dev_05` | Ambiguous mid-restock display with temporary tray | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_dsp_01` | `held_out` | `scene_ho_d01` / `outlet_ho_01` | Compliant organized accessory & demo shelf | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_dsp_02` | `held_out` | `scene_ho_d02` / `outlet_ho_02` | Non-compliant fallen demo unit and crowded shelf | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_dsp_03` | `held_out` | `scene_ho_d03` / `outlet_ho_03` | Low-light dim bay where tether routing cannot be read | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_dsp_04` | `held_out` | `scene_ho_d04` / `outlet_ho_04` | Overexposed specular glare across glass display table | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_dsp_05` | `held_out` | `scene_ho_d05` / `outlet_ho_05` | Missing view showing adjacent storage box instead of bay | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_dsp_06` | `held_out` | `scene_ho_d06` / `outlet_ho_06` | Ambiguous slight misalignment needing auditor check | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |

### 3.4 `rule_promotional_material_present` — 12 Slots (`6 dev` + `6 held_out`)

**Required evidence view:** Designated promotional zone showing the standee, brochure rack, or tent-card placement.

| Planned Image ID | Split | Scene / Outlet Group | Required Visual Scenario | Grouping / Related IDs | Expected Outcome | Provenance & License | Status |
|---|---|---|---|---|---|---|---|
| `acq_dev_prm_01` | `dev` | `scene_dev_p01` / `outlet_dev_01` | Compliant standee & counter tent-card in zone | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_prm_02` | `dev` | `scene_dev_p02` / `outlet_dev_02` | Non-compliant missing promotional standee (`before`) | `pair_dev_prm_02` (`before`) | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_prm_03` | `dev` | `scene_dev_p02` / `outlet_dev_02` | Corrected standee placed in designated corner (`after`) | `pair_dev_prm_02` (`after`: `acq_dev_prm_02`) | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_prm_04` | `dev` | `scene_dev_p03` / `outlet_dev_03` | Non-compliant empty brochure holder / crushed tent-card | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_prm_05` | `dev` | `scene_dev_p04` / `outlet_dev_04` | Missing required view cropped away from collateral zone | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_prm_06` | `dev` | `scene_dev_p05` / `outlet_dev_05` | Low-light blurry shot of counter promotional rack | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_prm_01` | `held_out` | `scene_ho_p01` / `outlet_ho_01` | Compliant standee & brochure holder installed cleanly | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_prm_02` | `held_out` | `scene_ho_p02` / `outlet_ho_02` | Non-compliant empty designated promotional zone (`before`) | `pair_ho_prm_02` (`before`) | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_prm_03` | `held_out` | `scene_ho_p02` / `outlet_ho_02` | Corrected zone with standee installed (`after`) | `pair_ho_prm_02` (`after`: `acq_ho_prm_02`) | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_prm_04` | `held_out` | `scene_ho_p03` / `outlet_ho_03` | Partially cropped tent-card corner off the frame | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_prm_05` | `held_out` | `scene_ho_p04` / `outlet_ho_04` | Overexposed whiteout over brochure holder | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_prm_06` | `held_out` | `scene_ho_p05` / `outlet_ho_05` | Ambiguous partially occluded standee behind chair | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |

### 3.5 `rule_inspection_area_clean` — 11 Slots (`5 dev` + `6 held_out`)

**Required evidence view:** Unobstructed wide view covering the floor and primary customer-facing surfaces of the inspection area.

| Planned Image ID | Split | Scene / Outlet Group | Required Visual Scenario | Grouping / Related IDs | Expected Outcome | Provenance & License | Status |
|---|---|---|---|---|---|---|---|
| `acq_dev_cln_01` | `dev` | `scene_dev_h01` / `outlet_dev_01` | Compliant clean tile floor and glass counter partition | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_cln_02` | `dev` | `scene_dev_h02` / `outlet_dev_02` | Non-compliant visible liquid spill and cup debris | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_cln_03` | `dev` | `scene_dev_h03` / `outlet_dev_03` | Low-light underexposed floor capture hiding surface detail | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_cln_04` | `dev` | `scene_dev_h04` / `outlet_dev_04` | Ambiguous floor reflection vs. possible moisture stain | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_cln_05` | `dev` | `scene_dev_h05` / `outlet_dev_05` | Overexposed backlit doorway glare washing out floor | `standalone` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_cln_01` | `held_out` | `scene_ho_h01` / `outlet_ho_01` | Compliant spotless service bay and glass partition | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_cln_02` | `held_out` | `scene_ho_h02` / `outlet_ho_02` | Non-compliant packaging trash & dust buildup (`before`) | `pair_ho_cln_02` (`before`) | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_cln_03` | `held_out` | `scene_ho_h02` / `outlet_ho_02` | Corrected cleaned floor & surface (`after`) | `pair_ho_cln_02` (`after`: `acq_ho_cln_02`) | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_cln_04` | `held_out` | `scene_ho_h03` / `outlet_ho_03` | Blurred floor shot failing clarity check | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_cln_05` | `held_out` | `scene_ho_h04` / `outlet_ho_04` | Cropped upward framing omitting customer floor area | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_cln_06` | `held_out` | `scene_ho_h05` / `outlet_ho_05` | Ambiguous shadow/smudge streak on glass partition | `standalone` | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |

### 3.6 `rule_reference_display_match` — 12 Slots (`6 dev` + `6 held_out`)

**Required evidence view:** Front-facing view of the display matching the framing of the approved reference image *(each split keeps its own paired approved reference baselines in `reference_images[]`)*.

| Planned Image ID | Split | Scene / Outlet Group | Required Visual Scenario | Grouping / Reference ID | Expected Outcome | Provenance & License | Status |
|---|---|---|---|---|---|---|---|
| `acq_dev_ref_01` | `dev` | `scene_dev_r01` / `outlet_dev_01` | Compliant display matching approved planogram reference | `ref_dev_baseline_01` (needed) | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_ref_02` | `dev` | `scene_dev_r02` / `outlet_dev_02` | Non-compliant fixture & topper mismatch (`before`) | `ref_dev_baseline_02`, `pair_dev_ref_02` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_ref_03` | `dev` | `scene_dev_r02` / `outlet_dev_02` | Corrected display re-aligned to match reference (`after`) | `ref_dev_baseline_02`, `pair_dev_ref_02` | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_ref_04` | `dev` | `scene_dev_r03` / `outlet_dev_03` | Non-compliant absent campaign unit where reference expects one | `ref_dev_baseline_03` (needed) | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_ref_05` | `dev` | `scene_dev_r04` / `outlet_dev_04` | Severe oblique framing preventing reference comparison | `ref_dev_baseline_04` (needed) | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_dev_ref_06` | `dev` | `scene_dev_r05` / `outlet_dev_05` | Ambiguous minor SKU spacing shift vs. reference | `ref_dev_baseline_05` (needed) | TBD (annotate after capture) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_ref_01` | `held_out` | `scene_ho_r01` / `outlet_ho_01` | Compliant display matching held-out approved reference | `ref_ho_baseline_01` (needed) | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_ref_02` | `held_out` | `scene_ho_r02` / `outlet_ho_02` | Non-compliant missing banner vs. approved reference | `ref_ho_baseline_02` (needed) | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_ref_03` | `held_out` | `scene_ho_r03` / `outlet_ho_03` | Non-compliant wrong fixture layout vs. reference | `ref_ho_baseline_03` (needed) | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_ref_04` | `held_out` | `scene_ho_r04` / `outlet_ho_04` | Cropped/blurred photo unable to verify full reference bay | `ref_ho_baseline_04` (needed) | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_ref_05` | `held_out` | `scene_ho_r05` / `outlet_ho_05` | Low-light underexposed end-cap comparison capture | `ref_ho_baseline_05` (needed) | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |
| `acq_ho_ref_06` | `held_out` | `scene_ho_r06` / `outlet_ho_06` | Ambiguous seasonal variant requiring auditor review | `ref_ho_baseline_06` (needed) | TBD (dual annotation required) | Real/staged dealership photo; release pending | `needed` |

---

## 4. Independent Dual-Annotator Protocol & Templates

No second independent annotator has reviewed held-out cases yet because `0` held-out images exist (`annotation_status: "pending"`). Once held-out photos are acquired, **two distinct independent annotators** must complete blind reviews before any agreement or reconciliation entry is recorded.

### 4.1 Independent Annotator Record Template (Repeat Independently per Annotator)

```yaml
annotator_record:
  annotator_id: "<pseudonymous_annotator_id>"   # Must be two distinct reviewers on held_out
  annotation_status: "pending"                   # pending | submitted
  image_id: "<image_id>"
  rule_id: "<rule_id>"
  proposed_outcome: "<pass | fail | insufficient_evidence | needs_review>"
  supporting_evidence: "<Direct visual facts observable in this frame>"
  visible_defects_or_missing_objects: "<List visible defects OR note objects completely absent>"
  bounding_region_candidates:
    # Emit ONLY for physically visible objects/defects in EXIF-normalized [0.0, 1.0] bounds;
    # leave empty [] for absent/missing objects or unverified cropped targets.
    - evidence_id: "<image_id>"
      label: "<visible_defect_label>"
      x_min: 0.0
      y_min: 0.0
      x_max: 0.0
      y_max: 0.0
  annotator_judgement_confidence: "<high | medium | low — human judgement clarity, never model score>"
  reasoning_and_known_ambiguity: "<Why the visual cue meets/fails criterion and any lighting/angle caveats>"
```

### 4.2 Disagreement Reconciliation Record Template (Required for `held_out`)

```yaml
reconciliation_record:
  image_id: "<image_id>"
  rule_id: "<rule_id>"
  annotator_1_id: "<annotator_1_id>"
  annotator_1_outcome: "<pass | fail | insufficient_evidence | needs_review>"
  annotator_2_id: "<annotator_2_id>"
  annotator_2_outcome: "<pass | fail | insufficient_evidence | needs_review>"
  agreement: "<agree | disagree>"
  reconciler_id: "<independent_reviewer_or_lead_auditor>"
  reconciliation_decision: "<final pass | fail | insufficient_evidence | needs_review>"
  reconciliation_rationale: "<Explicit justification referencing the frozen rule criterion>"
  annotation_status: "reconciled"
```
