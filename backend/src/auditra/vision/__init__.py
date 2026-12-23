"""Vision analysis contracts for Auditra AI.

Kept independent of FastAPI, SQLAlchemy, storage paths, and model SDKs.
"""

from auditra.vision.contracts import (
    AllowedMediaType,
    AnalysisJobInput,
    AnalysisJobResult,
    AnalysisRequest,
    BoundingRegion,
    EvidenceInput,
    JobPurpose,
    MultiRuleVisionService,
    ProcessingStatus,
    ProposedFinding,
    ProposedFindingV2,
    ProposedOutcome,
    QualityWarning,
    QualityWarningCode,
    ReferenceImageInput,
    TokenUsage,
    VerificationMode,
    VisionAnalyzer,
)

__all__ = [
    "AllowedMediaType",
    "AnalysisJobInput",
    "AnalysisJobResult",
    "AnalysisRequest",
    "BoundingRegion",
    "EvidenceInput",
    "JobPurpose",
    "MultiRuleVisionService",
    "ProcessingStatus",
    "ProposedFinding",
    "ProposedFindingV2",
    "ProposedOutcome",
    "QualityWarning",
    "QualityWarningCode",
    "ReferenceImageInput",
    "TokenUsage",
    "VerificationMode",
    "VisionAnalyzer",
]
