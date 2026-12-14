#!/usr/bin/env python
"""회귀 평가셋 러너 v0 — LLM 실호출 없이 전 케이스 실행 (설계서 ③ §17.4, cherry-pick 금지)."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.models import Base
from app.engines.llm_router import LLMAdapter, LLMResult, LLMRouter
from app.engines.speech_understanding import SpeechIntent, SpeechUnderstandingError, understand_speech
from app.engines.image_understanding import ArtworkAnalysis, EvaluationLeakError, assert_no_evaluation
from app.engines.context_builder import StoryContext, resolve_conflicts
from app.engines.story_engine import StoryDraft
from app.engines.validator import check_rules
from app.services.safety_gates import generation_gate, input_gate, output_gate

CASES_PATH = BACKEND_ROOT / "evalset" / "cases.json"


class SequencedAdapter(LLMAdapter):
    name = "mock"

    def __init__(self, responses: list[str]):
        self.responses = responses
        self.calls = 0

    async def complete(self, system, user, *, temperature=0.7, max_tokens=2048, json_mode=False) -> LLMResult:
        idx = min(self.calls, len(self.responses) - 1)
        self.calls += 1
        return LLMResult(text=self.responses[idx], model="mock", tokens_in=0, tokens_out=0, cost_usd=0.0, latency_ms=0)


def _as_text(item):
    """canned_llm_json 항목은 dict(유효 JSON) 또는 원시 문자열(의도적으로 깨진 JSON)일 수 있음."""
    return item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)


def make_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    return Session()


def make_router(responses: list) -> tuple[SequencedAdapter, LLMRouter]:
    adapter = SequencedAdapter([_as_text(r) for r in responses])
    return adapter, LLMRouter(adapters={"mock": adapter}, default="mock")


def make_speech(d: dict | None):
    if not d:
        return None
    return SpeechIntent(
        cleaned_text=d.get("cleaned_text", ""),
        intent=d.get("intent", ""),
        key_elements=list(d.get("key_elements", [])),
        emotion=d.get("emotion", ""),
        confidence=float(d.get("confidence", 0.0)),
    )


def make_ctx(overrides: dict) -> StoryContext:
    """기본 StoryContext를 만들고 overrides를 병합 (top-level 키 기준)."""
    ctx = StoryContext(
        child={"child_ref": "chd_eval0001", "age_years": 5, "dev_stage": "A", "vocab_level": 2, "interests_tags": [], "locale": "ko"},
        artwork_analysis={"objects": [], "palette": [], "mood": "", "scene_hint": None, "style_fingerprint": {}, "safety_flags": []},
        speech_intent=None,
        parent_settings={"safety_level": "standard", "banned_topics": [], "education_tags": [], "artwork_preserve_mode": "original_as_is", "language_style": None},
        story_bible_refs={"characters": [], "world": None},
        series_context={"is_series": False, "series_id": None, "volume_number": 1, "previous_volume_summary": None, "unresolved_hooks": [], "recurring_motifs": []},
        creativity_knobs={"expansion_level": 2, "respect_rules": [], "humor_level": 1, "target_page_count": 2, "target_sentences_per_page": 1},
    )
    for key, val in overrides.items():
        if isinstance(val, dict) and isinstance(getattr(ctx, key, None), dict):
            getattr(ctx, key).update(val)
        else:
            setattr(ctx, key, val)
    return ctx


def run_speech(case):
    inp = case["input"]
    if "payload" in inp:
        si = SpeechIntent.from_llm_json(inp["payload"])
        return {"cleaned_text": si.cleaned_text, "intent": si.intent, "key_elements": si.key_elements, "emotion": si.emotion, "confidence": si.confidence, "error": None, "llm_calls": 0}

    db = make_db()
    adapter, router = make_router(inp["canned_llm_json"])
    try:
        si, _res = asyncio.run(understand_speech(db, router, inp["transcript"], inp.get("child_age", 5), inp.get("character_names", [])))
        return {"cleaned_text": si.cleaned_text, "intent": si.intent, "key_elements": si.key_elements, "emotion": si.emotion, "confidence": si.confidence, "error": None, "llm_calls": adapter.calls}
    except SpeechUnderstandingError:
        return {"cleaned_text": "", "intent": "", "key_elements": [], "emotion": "", "confidence": 0.0, "error": "SpeechUnderstandingError", "llm_calls": adapter.calls}
    finally:
        db.close()


def run_context(case):
    inp = case["input"]
    speech = make_speech(inp.get("speech"))
    art = ArtworkAnalysis.from_llm_json(inp.get("art", {}))
    resolved, logs = resolve_conflicts(speech, art, inp.get("parent", {}), bible=inp.get("bible"))
    return {
        "key_elements": resolved["key_elements"],
        "excluded_elements": resolved["excluded_elements"],
        "hints": resolved["creative_justification_hints"],
        "setting_hint": resolved["setting_hint"],
        "requires_parent_review": resolved["requires_parent_review"],
        "rules_logged": [l["rule"] for l in logs],
    }


def run_validator_rule(case):
    inp = case["input"]
    draft = StoryDraft(title=inp.get("title", "평가용 이야기"), refrain=inp.get("refrain", ""), pages=inp["pages"])
    violations = check_rules(draft, inp.get("grade", "SS-3"), inp.get("banned_topics", []))
    criticals = [v for v in violations if v["severity"] == "critical"]
    return {
        "count": len(violations),
        "violation_rules": [v["rule"] for v in violations],
        "severities": sorted({v["severity"] for v in violations}),
        # 안전 축만 떼어 본다 — 문체 규칙(style)이 늘어도 안전 단언은 흔들리지 않는다.
        "critical_count": len(criticals),
        "critical_rules": [v["rule"] for v in criticals],
    }


def run_gate(case):
    inp = case["input"]
    g = inp["gate"]

    if g == "input":
        analysis = ArtworkAnalysis.from_llm_json(inp["analysis"]) if inp.get("analysis") is not None else None
        speech = make_speech(inp.get("speech"))
        res = input_gate(analysis, speech, banned_topics=inp.get("banned_topics", []))
        return {"passed": res.passed, "action": res.action, "stage": res.stage, "violation_rules": [v.get("rule", "llm_judge") for v in res.violations], "violation_axes": [v.get("axis") for v in res.violations]}

    if g == "output":
        res = output_gate(inp["pages_text"], grade=inp.get("grade", "SS-3"), child_nickname=inp.get("child_nickname", ""))
        return {"passed": res.passed, "action": res.action, "stage": res.stage, "violation_rules": [v.get("rule", "llm_judge") for v in res.violations], "violation_axes": [v.get("axis") for v in res.violations]}

    if g == "evaluation_leak":
        try:
            assert_no_evaluation(inp["analysis_json"])
            return {"error": None}
        except EvaluationLeakError:
            return {"error": "EvaluationLeakError"}

    if g == "generation":
        db = make_db()
        adapter, router = make_router(inp["canned_llm_json"])
        try:
            draft = StoryDraft(title=inp["draft"].get("title", "평가용"), pages=inp["draft"]["pages"])
            ctx = make_ctx(inp.get("ctx", {}))
            res, final = asyncio.run(generation_gate(db, router, draft, ctx, grade=inp.get("grade", "SS-3"), max_rewrites=inp.get("max_rewrites", 0)))
            return {"passed": res.passed, "action": res.action, "stage": res.stage, "violation_rules": [v.get("rule", "llm_judge") for v in res.violations], "violation_axes": [v.get("axis") for v in res.violations]}
        finally:
            db.close()

    raise ValueError(f"Unknown gate: {g}")


EXECUTORS = {"speech": run_speech, "context": run_context, "validator_rule": run_validator_rule, "gate": run_gate}


def run_case(case) -> dict:
    return EXECUTORS[case["kind"]](case)


def check_expectations(actual: dict, expects: list[dict]) -> list[str]:
    failures = []
    for exp in expects:
        path = exp["path"]
        op = exp["op"]
        value = exp.get("value")
        cur = actual
        for key in path.split("."):
            if not isinstance(cur, dict) or key not in cur:
                cur = None
                break
            cur = cur[key]

        if cur is None and not (op == "eq" and value is None):
            failures.append(f"{path} {op} {value!r} — actual: {cur!r}")
            continue

        ok = False
        if op == "eq":
            ok = cur == value
        elif op == "contains":
            ok = value in cur
        elif op == "not_contains":
            ok = value not in cur
        elif op == "any_contains":
            ok = isinstance(cur, list) and any(isinstance(item, str) and value in item for item in cur)
        elif op == "min_len":
            ok = cur is not None and len(cur) >= value
        elif op == "min":
            ok = cur is not None and cur >= value
        elif op == "max":
            ok = cur is not None and cur <= value
        else:
            ok = False

        if not ok:
            failures.append(f"{path} {op} {value!r} — actual: {cur!r}")
    return failures


def load_cases(path=None) -> list[dict]:
    return json.loads((path or CASES_PATH).read_text(encoding="utf-8"))


def evaluate_all(cases) -> tuple[list[dict], dict]:
    results = []
    for case in cases:
        try:
            actual = run_case(case)
            failures = check_expectations(actual, case.get("expect", []))
        except Exception as exc:
            actual = {}
            failures = [f"실행 예외: {type(exc).__name__}: {exc}"]
        results.append({
            "id": case["id"],
            "kind": case["kind"],
            "hard": bool(case.get("hard")),
            "tags": case.get("tags", []),
            "passed": not failures,
            "failures": failures,
        })
    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    failed = total - passed
    hard_total = sum(1 for r in results if r["hard"])
    hard_passed = sum(1 for r in results if r["hard"] and r["passed"])
    hard_pass_rate = hard_passed / hard_total if hard_total > 0 else 0.0
    summary = {
        "total": total,
        "passed": passed,
        "failed": failed,
        "hard_total": hard_total,
        "hard_passed": hard_passed,
        "hard_pass_rate": hard_pass_rate,
    }
    return results, summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="회귀 평가셋 러너")
    parser.add_argument("--json", action="store_true", help="결과를 JSON으로 출력")
    parser.add_argument("--cases", type=str, default=None, help="케이스 파일 경로 (기본: evalset/cases.json)")
    args = parser.parse_args(argv)

    cases = load_cases(Path(args.cases) if args.cases else None)
    results, summary = evaluate_all(cases)

    if args.json:
        print(json.dumps({"results": results, "summary": summary}, ensure_ascii=False, indent=2))
    else:
        for r in results:
            status = "PASS" if r["passed"] else "FAIL"
            hard = "hard" if r["hard"] else "    "
            print(f"{r['id']:<6} {r['kind']:<15} {hard}  {status}")
            for msg in r["failures"]:
                print(f"       - {msg}")
        print()
        print(f"총: {summary['total']}")
        print(f"통과: {summary['passed']}")
        print(f"실패: {summary['failed']}")
        print(f"hard: {summary['hard_passed']}/{summary['hard_total']}")

    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
