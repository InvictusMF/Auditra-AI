# Counter Photo Evaluation Dataset

Non-sensitive sample photographs for evaluating Batch 1 rule `rule_counter_unobstructed` (*"Counter Unobstructed"*) against [`manifest.json`](manifest.json).

## Dataset Inventory

| Case | Image | Format & Size | Expected Outcome | Provenance | Scene Description |
|---|---|---|---|---|---|
| `case_1` | [`clear_counter.jpg`](clear_counter.jpg) | JPEG (`1344x756`) | `pass` | AI-generated synthetic sample | Wide view of a clean modern electronics checkout counter and completely unobstructed tiled customer approach path. |
| `case_2` | [`obstructed_counter.jpg`](obstructed_counter.jpg) | JPEG (`1344x756`) | `fail` | AI-generated synthetic sample | Wide view of an electronics checkout counter with stacked cardboard boxes, coiled cables, and a tall floor standee blocking the customer approach path. |
| `case_3` | [`cropped_approach.jpg`](cropped_approach.jpg) | JPEG (`1344x756`) | `insufficient_evidence` | AI-generated synthetic sample | Tightly framed upper-counter shot cropped just below the countertop edge, omitting the floor and customer approach path. |
| `case_4` | [`corrected_counter.jpg`](corrected_counter.jpg) | JPEG (`1344x756`) | `pass` | AI-generated synthetic edit of `obstructed_counter.jpg` | Same checkout counter environment as `case_2` after removing all cardboard boxes, loose cables, and the promotional floor standee. |

## Dataset Rules & Privacy

- All four images are **AI-generated synthetic retail checkout samples** created specifically for this evaluation set.
- No identifiable people, faces, real store data, personal information, or third-party unlicensed photographs are present.
- Pre-inference expected outcomes are locked in [`manifest.json`](manifest.json) without fabricating evaluation results.

## Running Evaluation

1. Configure `AUDITRA_GEMINI_API_KEY` locally in `backend/.env` (never commit real keys).
2. From `backend/`, run:
   ```powershell
   uv run python -m auditra.vision.evaluate
   ```
   *(Or `python -m uv run python -m auditra.vision.evaluate` if `uv` is invoked via Python.)*
3. Reports are saved to `backend/evaluation/reports/evaluation_report.json` and `backend/evaluation/reports/evaluation_report.csv`.
