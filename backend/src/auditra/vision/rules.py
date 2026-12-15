"""Canonical Batch 2 pilot rule catalog and rule-agnostic validation helpers.

The six pilot rules defined here provide canonical criteria, rubrics, and known
limitations for pilot checklists and evaluation. The Batch 2 vision engine remains
rule-agnostic and accepts any dynamically configured frozen rule supplied via
`AnalysisJobInput`.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from auditra.vision.contracts import AnalysisJobInput


class PilotRuleDefinition(BaseModel):
    """Canonical specification for a Batch 2 pilot visual inspection rule."""

    model_config = ConfigDict(frozen=True)

    rule_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    category: str = Field(min_length=1)
    observable_criterion: str = Field(min_length=1)
    required_view: str = Field(min_length=1)
    reference_image_required: bool = False
    pass_criteria: str = Field(min_length=1)
    fail_criteria: str = Field(min_length=1)
    insufficient_evidence_criteria: str = Field(min_length=1)
    needs_review_criteria: str = Field(min_length=1)
    known_limitations: str = Field(min_length=1)

    @property
    def rule_criterion(self) -> str:
        """Return criterion text matching the `AnalysisJobInput.rule_criterion` field."""
        return self.observable_criterion


_PILOT_RULE_LIST: tuple[PilotRuleDefinition, ...] = (
    PilotRuleDefinition(
        rule_id="rule_counter_unobstructed",
        display_name="Counter Unobstructed",
        category="store_operations",
        observable_criterion=(
            "The entire checkout and service counter surface and its direct customer "
            "approach path must remain clear of boxes, promotional standees, loose "
            "cables, and temporary clutter."
        ),
        required_view=(
            "Full checkout counter and unobstructed customer approach captured in one frame."
        ),
        reference_image_required=False,
        pass_criteria="Clear counter surface and unobstructed customer approach path.",
        fail_criteria="Visible boxes, promotional standees, loose cables, or clutter blocking the counter or approach.",
        insufficient_evidence_criteria="Customer floor approach or counter surface is cropped out, obscured, or unreadable.",
        needs_review_criteria="An ambiguous object or partial reflection prevents confident pass/fail determination.",
        known_limitations="Cannot verify locked storage or areas off-camera.",
    ),
    PilotRuleDefinition(
        rule_id="rule_promo_signage_visible",
        display_name="Promotional Signage Visibility",
        category="brand_merchandising",
        observable_criterion=(
            "Required promotional signage in the designated display area must be "
            "visibly installed, unobstructed, intact, and legible."
        ),
        required_view=(
            "Full view of the designated promotional signage wall or display zone."
        ),
        reference_image_required=False,
        pass_criteria="Required promotional signage is visibly present, intact, and legible.",
        fail_criteria="Promotional signage is missing, heavily obscured, fallen, or visibly damaged.",
        insufficient_evidence_criteria="Signage zone is out of frame, heavily cropped, or obscured by severe glare.",
        needs_review_criteria="Signage is captured at a partial angle or with borderline legibility requiring human inspection.",
        known_limitations="Cannot verify campaign dates if small print text is unreadable.",
    ),
    PilotRuleDefinition(
        rule_id="rule_product_display_organized",
        display_name="Product Display Organization",
        category="merchandising_display",
        observable_criterion=(
            "Demo units and retail product displays must be neatly spaced, upright, "
            "and aligned on shelves or display tables without tangled security tethers."
        ),
        required_view=(
            "Wide front-facing view of the full product display table or shelving bay."
        ),
        reference_image_required=False,
        pass_criteria="Demo units and products are neatly spaced, upright, and cleanly arranged.",
        fail_criteria="Products or demo units are disheveled, fallen over, crowded, or have tangled displays/cables.",
        insufficient_evidence_criteria="Shelf or display table is cut off or too blurry/dark to inspect arrangement.",
        needs_review_criteria="Display shows partial transition or mid-restock ambiguity requiring human review.",
        known_limitations="Cannot verify device power-on state or software configuration.",
    ),
    PilotRuleDefinition(
        rule_id="rule_promotional_material_present",
        display_name="Promotional Material Presence",
        category="brand_merchandising",
        observable_criterion=(
            "Required promotional collateral such as floor standees, brochure holders, "
            "or counter tent-cards must be visibly present in the designated zone."
        ),
        required_view=(
            "Designated promotional zone showing the standee, brochure rack, or tent-card placement."
        ),
        reference_image_required=False,
        pass_criteria="Standee, brochure holder, or tent-card is visibly present in the designated zone.",
        fail_criteria="Designated promotional zone is clearly empty of required promotional collateral.",
        insufficient_evidence_criteria="Designated promotional zone is cropped out or not identifiable in the frame.",
        needs_review_criteria="Promotional material is partially occluded or ambiguous requiring human confirmation.",
        known_limitations="Cannot verify print stock quantities inside brochure holders.",
    ),
    PilotRuleDefinition(
        rule_id="rule_inspection_area_clean",
        display_name="Designated Inspection Area Cleanliness",
        category="store_hygiene",
        observable_criterion=(
            "Floors, glass partitions, and customer-facing surfaces in the designated "
            "inspection area must be visibly clean and free of trash, spills, or heavy dust."
        ),
        required_view=(
            "Unobstructed wide view covering the floor and primary customer-facing surfaces of the inspection area."
        ),
        reference_image_required=False,
        pass_criteria="Floor, glass, and customer-facing surfaces appear visibly clean.",
        fail_criteria="Visible trash, liquid spills, debris, or heavy dust buildup on floors or surfaces.",
        insufficient_evidence_criteria="Photograph is too dark, too blurry, or cropped to verify surface cleanliness.",
        needs_review_criteria="Visual ambiguity between surface reflections/glare and stains requires human review.",
        known_limitations="Cannot detect odors or surface stickiness.",
    ),
    PilotRuleDefinition(
        rule_id="rule_reference_display_match",
        display_name="Approved Reference Display Comparison",
        category="visual_merchandising",
        observable_criterion=(
            "The submitted store display layout, fixture positioning, and visual "
            "arrangement must match the supplied approved reference display photograph."
        ),
        required_view=(
            "Front-facing view of the display matching the framing of the approved reference image."
        ),
        reference_image_required=True,
        pass_criteria="Submitted display layout and visual placement match the approved reference.",
        fail_criteria="Clear layout, fixture placement, or display arrangement mismatch relative to the approved reference.",
        insufficient_evidence_criteria="Camera angle differs too starkly, target area is cropped, or reference comparison cannot be made.",
        needs_review_criteria="Minor permissible layout variations require human auditor judgment.",
        known_limitations="Cannot verify exact product SKUs if small packaging labels are unreadable.",
    ),
)

PILOT_RULES: dict[str, PilotRuleDefinition] = {
    rule.rule_id: rule for rule in _PILOT_RULE_LIST
}


def list_pilot_rules() -> tuple[PilotRuleDefinition, ...]:
    """Return all canonical Batch 2 pilot rule definitions in catalog order."""
    return _PILOT_RULE_LIST


def get_pilot_rule(rule_id: str) -> PilotRuleDefinition | None:
    """Return a pilot rule definition if present; returns None for custom rules."""
    return PILOT_RULES.get(rule_id)


def is_reference_image_required(
    rule_id: str,
    *,
    explicit_required: bool = False,
) -> bool:
    """Determine whether a rule requires an approved reference image."""
    if explicit_required:
        return True
    pilot_rule = get_pilot_rule(rule_id)
    return bool(pilot_rule and pilot_rule.reference_image_required)


def validate_job_rule_inputs(job: AnalysisJobInput) -> str | None:
    """Validate rule-level preconditions for a frozen job without hardcoding custom IDs.

    Returns an error_code string (e.g. ``'missing_reference_image'``) if a hard
    precondition fails, or ``None`` when the job inputs are valid for evaluation.
    """
    if (
        is_reference_image_required(
            job.rule_id,
            explicit_required=job.reference_image_required,
        )
        and job.reference_image is None
    ):
        return "missing_reference_image"
    return None
