from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

DIMENSIONS = (
    "sentence_structure",
    "vocabulary",
    "grammar",
    "coherence",
    "elaboration",
    "causal_expression",
    "fluency",
    "pragmatics",
    "comprehension",
)
GATES = ("COMMIT", "DEFER", "REVIEW")


@dataclass
class SubjectProfile:
    age_months: Optional[int] = None
    l1: str = "ko"
    l2: Optional[str] = None
    exposure: Optional[Dict[str, float]] = None  # {"ko":0.6,"vi":0.4}
    dominant: Optional[str] = None  # None 이면 l1 로 간주


@dataclass
class Turn:
    speaker: str  # "child" | "adult"
    text: str


@dataclass
class LanguageSample:
    sample_id: str
    subject_ref: str
    host: str  # host application identifier (e.g., "storyseed")
    text: str  # 정규화 금지 원문
    source: str  # "stt" | "typed" | "ocr" | "human_transcript"
    stt_raw: Optional[str] = None
    turns: Optional[List[Turn]] = None
    context: Optional[dict] = None
    subject_profile: Optional[SubjectProfile] = None
    audio_path: Optional[str] = None                 # 있으면 유창성 추출기가 파형을 읽는다
    word_timestamps: Optional[List[dict]] = None     # [{"w","s","e"}] STT 단어 시각, 선택
    audio_quality_ok: bool = True                    # 숙주 AQG 결과. False 면 fluency 게이트 REVIEW
    register: str = "spontaneous"                    # 발화 양식: spontaneous | conversation | read_aloud_written. 참조 밴드는 같은 register 만 적용


@dataclass
class FeatureEvent:
    type: str
    severity: float  # 0..1
    evidence_text: str
    pos_start: int
    pos_end: int
    confidence: float  # 0..1
    extractor: str  # e.g. "rule:sentence/0.1"
    gate: str = "COMMIT"
    value: Optional[float] = None
    token: Optional[str] = None
    count: Optional[int] = None
    t_start: Optional[float] = None   # 오디오 이벤트의 시각 범위(초), 텍스트 이벤트는 None
    t_end: Optional[float] = None

    def __post_init__(self) -> None:
        if self.evidence_text is None or self.evidence_text.strip() == "":
            raise ValueError("evidence_text must be non-empty and not only whitespace")
        if self.pos_start < 0:
            raise ValueError("pos_start must be >= 0")
        if self.pos_end < self.pos_start:
            raise ValueError("pos_end must be >= pos_start")
        if not (0.0 <= self.severity <= 1.0):
            raise ValueError("severity must be within 0..1")
        if not (0.0 <= self.confidence <= 1.0):
            raise ValueError("confidence must be within 0..1")
        if self.gate not in GATES:
            raise ValueError("gate must be one of GATES")
        if (self.t_start is None) != (self.t_end is None):
            raise ValueError("t_start and t_end must be given together")
        if self.t_start is not None and (self.t_start < 0 or self.t_end < self.t_start):
            raise ValueError("t_end must be >= t_start >= 0")


@dataclass
class AnalysisOutput:
    engine_version: str
    metrics: Dict[str, Any]
    dimensions: Dict[str, Optional[float]]  # keys == DIMENSIONS, 모두 존재
    gates: Dict[str, dict]  # {dim: {"gate": str, "reason": Optional[str]}}
    feature_events: List[FeatureEvent]
    age_comparison: Dict[str, dict]
    notes: List[str]

    def to_dict(self) -> dict:
        data = asdict(self)
        data["feature_events"] = [asdict(ev) for ev in self.feature_events]
        return data


def validate_event_against_text(ev: FeatureEvent, text: str) -> None:
    if ev.pos_end > len(text):
        raise ValueError("pos_end exceeds text length")
