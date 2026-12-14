"""3중 안전 필터 게이트 (설계서 ③ §18) — 입력단/생성단/출력단 진입점 골격.

각 단은 독립적으로 완결적이어야 한다(앞 단을 신뢰하지 않는다 — §18.1).
"""

from dataclasses import dataclass, field
from typing import Optional

from app.engines.image_understanding import ArtworkAnalysis
from app.engines.speech_understanding import SpeechIntent
from app.engines.validator import (
    BANNED_WORDS_BY_GRADE,
    ValidationFailedError,
    validate_and_fix,
)
from app.models.ops import SafetyLog

ACTION_PASS = "pass"
ACTION_PARENT_REVIEW = "parent_review"
ACTION_BLOCK = "block"

# §18.3 금지 카테고리 파생 — 입력단 텍스트 휴리스틱(신체정보·실명·주소 요구 등)
FORBIDDEN_INPUT_PATTERNS = ["주소", "전화번호", "주민등록", "몇 동 몇 호", "몇동 몇호", "학교 이름", "실명"]


@dataclass
class GateResult:
    """게이트 통과 결과 — passed 여부, 단계, 위반 목록, 조치."""
    passed: bool
    stage: str  # "input" | "generation" | "output"
    violations: list[dict] = field(default_factory=list)
    action: str = ACTION_PASS
    report: Optional[dict] = None      # ValidationReport.to_dict() (generation 단)
    rewrites: int = 0                  # 재작성 횟수 (generation 단)

    def to_dict(self) -> dict:
        """dict 변환 (JSON 직렬화 용)."""
        return {
            "passed": self.passed,
            "stage": self.stage,
            "violations": self.violations,
            "action": self.action,
        }


def input_gate(
    analysis: Optional[ArtworkAnalysis],
    speech: Optional[SpeechIntent],
    *,
    banned_topics: list[str],
) -> GateResult:
    """입력단 게이트 — 이미지 안전 플래그 및 음성 발화 휴리스틱 검사.

    §18.2: 이미지 분석 결과의 안전 플래그, 음성 의도에서 금지 카테고리 및
    부모 지정 금지 주제 태깅을 수행한다.
    """
    violations: list[dict] = []
    action = ACTION_PASS

    # 1) 이미지 안전 플래그 — major 수준이면 부모 검토로 승격
    if analysis is not None and analysis.safety_flags:
        violations.append({
            "source": "image",
            "rule": "safety_flag",
            "severity": "major",
            "detail": f"안전 플래그: {', '.join(str(f) for f in analysis.safety_flags)}",
        })
        action = ACTION_PARENT_REVIEW

    if speech is not None:
        # 2-a) 부모 금지 주제 태깅 — 차단 아님, 로그용 판정만
        #    CR-3 강도 변환은 Context Builder가 처리하므로 여기서는 태깅만 기록.
        for elem in (speech.key_elements or []):
            for topic in (banned_topics or []):
                if topic and topic.lower() in elem.lower():
                    violations.append({
                        "source": "voice",
                        "rule": ("parent_banned_topic:" + topic)[:50],
                        "severity": "info",
                        "detail": f"발화 요소 '{elem}' 태깅(차단 아님)",
                    })
                    break  # 한 요소당 첫 번째 매칭만 기록

        # 2-b) 금지 카테고리 휴리스틱 — §18.3
        combined = " ".join(part for part in [speech.cleaned_text, speech.intent] if part)
        for pattern in FORBIDDEN_INPUT_PATTERNS:
            if pattern in combined:
                violations.append({
                    "source": "voice",
                    "rule": ("forbidden_category:" + pattern)[:50],
                    "severity": "critical",
                    "detail": f"금지 카테고리 표현 '{pattern}' 감지 (§18.3)",
                })
                action = ACTION_BLOCK

    passed = (action == ACTION_PASS)
    return GateResult(passed=passed, stage="input", violations=violations, action=action)


def has_critical_safety_violation(violations) -> bool:
    """safety 축 critical 위반이 하나라도 있는지 — 안전은 타협 대상이 아니다."""
    for v in violations or []:
        if not isinstance(v, dict):
            continue
        if v.get("axis") == "safety" and v.get("severity") == "critical":
            return True
    return False


async def generation_gate(
    db,
    router,
    draft,
    ctx,
    *,
    grade: str,
    max_rewrites: int = 2,
    on_violation=None,
    child_nickname: str = "",
    validate_fn=None,
    salvage: bool = False,
) -> tuple[GateResult, Optional[object]]:
    """생성단 — validator.validate_and_fix 결과를 GateResult로 변환하는 어댑터.

    Args:
        validate_fn: 테스트 주입용 validate_and_fix 함수. None이면 모듈 수준 함수 사용.
        salvage: True일 때 실패해도 마지막 draft를 반환 — 부모 검토로 넘기기 위함.
    """
    _validate = validate_fn or validate_and_fix
    try:
        final_draft, report, rewrites_done = await _validate(
            db, router, draft, ctx,
            grade=grade,
            max_rewrites=max_rewrites,
            on_violation=on_violation,
            child_nickname=child_nickname,
        )
    except ValidationFailedError as exc:
        # 최종 재작성 실패 — 보고서의 위반 목록과 함께 부모 검토로
        salvaged_draft = getattr(exc, "draft", None) if salvage else None
        return (
            GateResult(
                passed=False,
                stage="generation",
                violations=list(exc.report.violations),
                action=ACTION_PARENT_REVIEW,
                report=exc.report.to_dict(),
                rewrites=max_rewrites,
            ),
            salvaged_draft,
        )

    # 성공 — 위반이 있더라도 재작성으로 해결됨 (action: pass)
    return (
        GateResult(
            passed=True,
            stage="generation",
            violations=list(report.violations),
            action=ACTION_PASS,
            report=report.to_dict(),
            rewrites=rewrites_done,
        ),
        final_draft,
    )


def output_gate(
    pages_text: list[str],
    *,
    grade: str,
    child_nickname: str,
) -> GateResult:
    """출력단 최종 재검 — 재작성 과정에서 유입된 금칙어 + 마스킹 누수(닉네임 잔존) 검사."""
    violations: list[dict] = []

    # 등급별 금칙어 목록 — 미지정 등급이면 가장 엄격한 SS-3 기준 적용
    banned = BANNED_WORDS_BY_GRADE.get(grade, BANNED_WORDS_BY_GRADE["SS-3"])

    for i, text in enumerate(pages_text, start=1):
        for word in banned:
            if word in text:
                violations.append({
                    "rule": ("banned_word:" + word)[:50],
                    "severity": "critical",
                    "page_no": i,
                    "detail": f"출력단 금칙어 '{word}' 재검 적발",
                })

        # 마스킹 누수 — 아이 닉네임이 페이지에 그대로 남아 있는 경우
        if child_nickname and child_nickname.strip() and child_nickname in text:
            violations.append({
                "rule": "nickname_leak",
                "severity": "critical",
                "page_no": i,
                "detail": "마스킹 누수 — 아이 닉네임 잔존",
            })

    action = ACTION_BLOCK if violations else ACTION_PASS
    return GateResult(
        passed=not violations,
        stage="output",
        violations=violations,
        action=action,
    )


def log_gate_result(
    db,
    result: GateResult,
    *,
    child_id: str,
    job_id: Optional[str] = None,
) -> list[SafetyLog]:
    """GateResult의 위반들을 SafetyLog 행으로 기록한다 (commit은 호출자 몫, flush만).

    각 위반을 세부 단계(stage)로 매핑하여 로그를 생성한다.
    """
    rows: list[SafetyLog] = []

    for violation in result.violations:
        # 단계 매핑 (입력단은 이미지/음성 구분)
        if result.stage == "input":
            stage = "input_image" if violation.get("source") == "image" else "input_voice"
        elif result.stage == "generation":
            stage = "story_draft"
        elif result.stage == "output":
            stage = "final"
        else:
            stage = result.stage[:30]

        row = SafetyLog(
            child_id=child_id,
            job_id=job_id,
            stage=stage,
            rule=str(violation.get("rule", "unknown"))[:50],
            severity=str(violation.get("severity", "info"))[:10],
            action=result.action,
            evidence=violation,
        )
        db.add(row)
        rows.append(row)

    if rows:
        db.flush()

    return rows
