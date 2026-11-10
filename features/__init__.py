"""Feature extraction and next-access prediction for disk I/O traces."""

from .extractor import (
    STATE_VECTOR_ORDER,
    FeatureExtractor,
    FeatureSnapshot,
    NormalizationConfig,
    replay_jsonl,
)
from .predictor import BlockPrediction, Candidate, CandidateGenerator
from .schema import (
    DEFAULT_PAGE_SIZE,
    SECTOR_SIZE_BYTES,
    EventValidationError,
    NormalizedAccess,
    normalize_event,
)

__all__ = [
    "DEFAULT_PAGE_SIZE",
    "SECTOR_SIZE_BYTES",
    "STATE_VECTOR_ORDER",
    "BlockPrediction",
    "Candidate",
    "CandidateGenerator",
    "EventValidationError",
    "FeatureExtractor",
    "FeatureSnapshot",
    "NormalizationConfig",
    "NormalizedAccess",
    "normalize_event",
    "replay_jsonl",
]
