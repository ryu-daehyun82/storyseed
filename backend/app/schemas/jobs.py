from datetime import datetime
from typing import Literal
from pydantic import BaseModel


class JobCreateRequest(BaseModel):
    # preview = 빠른 미리보기. 캐릭터 시트·참조 없이 텍스트만으로 그린다.
    # 쪽당 12초(정식 217초)라 12쪽이 2.4분에 끝나지만 캐릭터가 쪽마다 달라진다 —
    # 이야기·장면 구성을 먼저 확인하는 용도다.
    kind: Literal["full", "partial", "preview"] = "full"
    idempotency_key: str | None = None


class JobResponse(BaseModel):
    id: str
    status: str
    kind: str
    queued_at: datetime | None = None
    queued: bool = True


class JobStepInfo(BaseModel):
    step_name: str
    status: str
    attempt: int
    latency_ms: int | None = None


class JobDetailResponse(BaseModel):
    id: str
    status: str
    error_code: str | None = None
    total_cost_usd: float = 0.0
    steps: list[JobStepInfo] = []
