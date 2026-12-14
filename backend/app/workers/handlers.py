"""7단계 책 생성 파이프라인의 실제 핸들러 구현.

각 핸들러는 app.workers.pipeline의 register_handler를 통해 등록되며
실제 비즈니스 로직을 수행한다. 엔진 함수는 키워드 인자로 주입 가능해
테스트에서 fake로 대체할 수 있다 (기본값은 실제 함수).
"""
import asyncio
import dataclasses
import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.orm import Session

from app.models import Child, ChildProfile, Character
from app.models.creation import Project, Artwork, VoiceNote
from app.models.story import Story, StoryPage, Illustration, Book
from app.models.ops import GenerationJob

from app.core.config import get_settings
from app.core.storage import get_storage, Storage
from app.workers.pipeline import PipelineInputError
from app.workers.events import JobEvent, get_event_bus
from app.engines.llm_router import get_router, LLMRouter
from app.engines.image_understanding import understand_artwork, ArtworkAnalysis
from app.engines.speech_understanding import transcribe_audio, understand_speech, SpeechIntent
from app.engines.text_compress import compress_story_text
from app.services.language_snapshot import analyze_voice_note, snapshot_safely
from app.engines.context_builder import age_from_birth, dev_stage, build_story_context, StoryContext
from app.engines.protagonist import choose_protagonist_async, classify_label, personification_traits
from app.engines.story_engine import generate_story, StoryDraft
from app.engines.validator import grade_for_age, validate_and_fix
from app.engines.illustration import (
    DEFAULT_ARTWORK_MODE,
    EnhanceFailedError,
    ImageBudget,
    artwork_style_ref_key,
    enhance_artwork,
    generate_character_sheet,
    generate_page_illustration,
    generate_image,
    generate_sheet_from_artwork,
    get_enhanced_key,
    image_budget_for,
    GpuBackendUnavailableError,
    IllustrationError,
    gpu_load_model,
    image_concurrency,
    render_page_stage1,
    render_page_stage2,
    render_page_text_only,
    persist_page_illustration,
    render_page_illustration,
    resolve_artwork_mode,
)
from app.engines.layout import layout_book
from app.engines.tts import synthesize_story, synthesize
from app.engines.name_guard import sanitize_character_name
from app.services.bible_service import (
    get_or_create_bible,
    load_bible_context,
    create_character,
    find_character_by_name,
    apply_book_updates,
    snapshot_bible,
    is_registerable_origin,
    ORIGIN_SPEECH,
)
from app.services.safety_gates import (
    ACTION_BLOCK,
    ACTION_PARENT_REVIEW,
    generation_gate,
    has_critical_safety_violation,
    log_gate_result,
)


logger = logging.getLogger(__name__)

MAX_ARTWORKS = 6              # 한 이야기에 쓰는 원화 최대 장수
ARTWORK_CONCURRENCY = 3       # 그림 분석 동시 실행 상한 (rate limit 보호)
COMPRESS_THRESHOLD_CHARS = 3000   # 이 길이를 넘는 transcript는 UNDERSTANDING 단계에서 압축한다

# 주인공 선정 출처(ProtagonistPick.source) -> Bible 캐릭터 출처(origin) 매핑.
# 알 수 없는 출처는 보수적으로 vision(자동 등록 차단)으로 본다.
PROTAGONIST_SOURCE_TO_ORIGIN = {
    "speech": "speech",
    "speech_implicit": "speech",
    "artwork": "vision",
    "preset": "preset",
}


def _dedupe_key(name: str) -> str:
    """캐릭터 이름 비교용 정규화 키.

    UNDERSTANDING 이 이름 끝 "이"를 조사로 오인해 깎아 등록하는 경우가 있어
    (폴짝 vs 폴짝이) 같은 인물로 취급하기 위한 키다. 한국어에서 "폴짝이"가
    [폴짝+주격조사]인지 [이름 폴짝이]인지는 문법으로 판정 불가라, 이름을
    완벽히 뽑는 대신 두 표기를 같게 본다.

    3자 미만은 떼지 않는다 — "루이", "초이" 같은 두 글자 이름이 한 글자로 뭉개진다.
    """
    normalized = str(name or "").strip()
    if len(normalized) >= 3 and normalized.endswith("이"):
        return normalized[:-1]
    return normalized


def _load_bundle(db: Session, job: GenerationJob):
    """프로젝트/아동/프로필 로드. 누락 시 RuntimeError."""
    project = db.get(Project, job.project_id)
    if project is None:
        raise RuntimeError(f"프로젝트를 찾을 수 없습니다: {job.project_id}")
    child = db.get(Child, project.child_id)
    if child is None:
        raise RuntimeError(f"아동 정보를 찾을 수 없습니다: {project.child_id}")
    profile = db.get(ChildProfile, child.id)
    if profile is None:
        profile = ChildProfile(child_id=child.id)
        db.add(profile)
        db.flush()
    return project, child, profile


def _add_cost(db: Session, job: GenerationJob, cost: float) -> None:
    """누적 비용 반영 (커밋은 호출자가 수행)."""
    job.total_cost_usd = float(job.total_cost_usd or 0) + float(cost or 0)


def _release_lock_before(db: Session, fn):
    """외부 API를 기다리기 직전에 커밋해 SQLite 쓰기 락을 놓는 래퍼.

    이미지·TTS 호출은 한 건에 수십 초가 걸린다. 그 사이 트랜잭션이 열려 있으면
    다른 잡의 쓰기가 busy_timeout을 넘겨 "database is locked"로 죽는다.
    """
    async def wrapper(*args, **kwargs):
        db.commit()
        return await fn(*args, **kwargs)

    return wrapper


async def understanding_handler(
    db: Session,
    job: GenerationJob,
    ctx: dict,
    *,
    storage: Optional[Storage] = None,
    router: Optional[LLMRouter] = None,
    understand_artwork_fn=understand_artwork,
    transcribe_fn=transcribe_audio,
    understand_speech_fn=understand_speech,
    compress_fn=compress_story_text,
    enhance_fn=enhance_artwork,
    choose_protagonist_fn=choose_protagonist_async,
    snapshot_fn=analyze_voice_note,
) -> dict:
    """1단계: 그림 분석 + 음성 전사/의도 이해 + 긴 텍스트 압축 + 원화 보정(실패 시 원본 폴백)."""
    storage = storage or get_storage()
    router = router or get_router()
    project, child, _ = _load_bundle(db, job)

    age = age_from_birth(child.birth_year_month)
    bible_ctx = load_bible_context(db, child.id)
    bible_characters = bible_ctx["characters"]
    character_names = [c["name"] for c in bible_characters]

    # 원화 최대 6장 (업로드 순서) — 순서는 이야기 전개에 강제하지 않는다
    artworks = (
        db.query(Artwork)
        .filter(Artwork.project_id == project.id, Artwork.deleted_at.is_(None))
        .order_by(Artwork.created_at.asc(), Artwork.id.asc())
        .limit(MAX_ARTWORKS)
        .all()
    )
    artwork = artworks[0] if artworks else None

    # 최신 음성 메모
    voice = (
        db.query(VoiceNote)
        .filter(VoiceNote.project_id == project.id, VoiceNote.deleted_at.is_(None))
        .order_by(VoiceNote.created_at.desc(), VoiceNote.id.desc())
        .first()
    )

    if artwork is None and voice is None:
        raise PipelineInputError("그림도 이야기도 없습니다 — 그림이나 이야기 중 하나는 필요해요", error_code="INPUT_MISSING")

    cost = 0.0
    analysis = None
    analyses: list = []
    enhanced_count = 0

    if artworks:
        semaphore = asyncio.Semaphore(ARTWORK_CONCURRENCY)

        async def _analyze(row):
            """세마포어로 동시 실행을 제한하며 그림 1장을 분석한다."""
            async with semaphore:
                image_bytes = storage.get_bytes(
                    row.s3_key_normalized or row.s3_key_original
                )
                return await understand_artwork_fn(db, image_bytes)

        db.commit()   # 그림 분석(외부 API) 대기 전에 트랜잭션을 닫는다
        results = await asyncio.gather(*[_analyze(row) for row in artworks])

        for row, (row_analysis, ares) in zip(artworks, results):
            row.understanding = dataclasses.asdict(row_analysis)
            analyses.append(row_analysis)
            cost += ares.cost_usd

        analysis = analyses[0] if analyses else None

        # 원화 보정 — 한 건이 이미지 생성 API 호출이라 네트워크 대기가 대부분이다.
        # 동시에 돌리고, 동시 호출 수는 이미지 엔진의 세마포어(IMAGE_CONCURRENCY)가 제한한다.
        # 한 장이 실패해도 나머지는 진행하고 그 장은 원본으로 폴백한다.
        enhance_budget = ImageBudget(15 + len(artworks))
        enhance_results = await asyncio.gather(
            *[
                enhance_fn(
                    db,
                    storage,
                    row,
                    child_id=child.id,
                    budget=enhance_budget,
                    style_fp=(row.understanding or {}).get("style_fingerprint"),
                )
                for row in artworks
            ],
            return_exceptions=True,
        )
        for row, result in zip(artworks, enhance_results):
            if isinstance(result, EnhanceFailedError):
                logger.warning("원화 보정 실패 — 원본으로 폴백 (artwork=%s): %s", row.id, result)
            elif isinstance(result, Exception):
                logger.warning("원화 보정 건너뜀 (artwork=%s): %s", row.id, result)
            else:
                enhanced_count += 1
        db.commit()

    speech_dict = None
    intent = None
    compress_meta: dict | None = None      # 압축 지표(job_steps 기록용)
    child_quotes: list[str] = []
    speech_source = None                   # 이해·주인공 선정에 실제로 넣은 텍스트

    if voice is not None:
        if not voice.transcript:
            ext = (
                voice.s3_key_original.rsplit(".", 1)[-1]
                if "." in voice.s3_key_original
                else "webm"
            )
            tr = await transcribe_fn(
                storage.get_bytes(voice.s3_key_original),
                f"voice.{ext}",
                character_names,
            )
            voice.transcript = tr["text"]
            voice.transcript_confidence = tr.get("confidence")

        if voice.transcript and voice.transcript.strip():
            speech_source = voice.transcript

            # 긴 텍스트는 여기서 압축한다 — 업로드 응답을 붙잡지 않고, 아이는 "마법 기다리기" 화면을 보고 있다
            if len(voice.transcript) > COMPRESS_THRESHOLD_CHARS:
                try:
                    db.commit()   # 압축(LLM 다회 호출) 대기 전에 트랜잭션을 닫는다
                    compressed = await compress_fn(db, router, voice.transcript)
                    speech_source = (compressed.get("brief") or "").strip() or voice.transcript[:COMPRESS_THRESHOLD_CHARS]
                    child_quotes = [str(q) for q in (compressed.get("child_quotes") or [])]
                    cost += float(compressed.get("cost_usd") or 0.0)   # 압축 비용도 잡 비용에 합산
                    compress_meta = {
                        "was_compressed": bool(compressed.get("was_compressed")),
                        "chunks": int(compressed.get("chunks") or 0),
                        "skipped_chunks": int(compressed.get("skipped_chunks") or 0),
                        "mode": compressed.get("mode"),
                        "original_chars": len(voice.transcript),
                        "brief_chars": len(speech_source),
                        "cost_usd": float(compressed.get("cost_usd") or 0.0),
                    }
                    logger.info(
                        "긴 텍스트 압축 완료: 원문=%d자, 압축본=%d자, chunks=%d, skipped=%d, mode=%s, cost=$%.4f",
                        compress_meta["original_chars"],
                        compress_meta["brief_chars"],
                        compress_meta["chunks"],
                        compress_meta["skipped_chunks"],
                        compress_meta["mode"],
                        compress_meta["cost_usd"],
                    )
                except Exception as exc:
                    # 압축 실패는 치명적이지 않다 — 원문 앞부분으로 폴백하고 잡은 계속 진행한다
                    logger.warning("긴 텍스트 압축 실패 — 원문 앞부분으로 폴백: %s", exc)
                    speech_source = voice.transcript[:COMPRESS_THRESHOLD_CHARS]
                    child_quotes = []
                    compress_meta = {
                        "was_compressed": False,
                        "chunks": 0,
                        "skipped_chunks": 0,
                        "mode": None,
                        "original_chars": len(voice.transcript),
                        "brief_chars": len(speech_source),
                        "cost_usd": 0.0,
                        "error": str(exc),
                    }

            intent, sres = await understand_speech_fn(
                db, router, speech_source, age, character_names
            )
            cost += sres.cost_usd

            # 아이 대사 보존이 최우선 — cleaned_text가 이야기 프롬프트에 그대로 실리므로 원문 대사를 덧붙인다
            if child_quotes:
                quote_block = "\n".join(f'"{q}"' for q in child_quotes)
                intent = dataclasses.replace(
                    intent,
                    cleaned_text=f"{intent.cleaned_text}\n[아이가 한 말]\n{quote_block}".strip(),
                )

            speech_dict = dataclasses.asdict(intent)

            # 원문(voice.transcript)은 절대 덮어쓰지 않는다.
            # SQLite JSON 변경추적 함정 — 기존 dict를 in-place 수정하지 말고 새 dict를 재할당한다.
            understanding_payload = dict(speech_dict)
            if compress_meta is not None:
                understanding_payload["compressed_brief"] = speech_source
                understanding_payload["was_compressed"] = compress_meta["was_compressed"]
                understanding_payload["chunks"] = compress_meta["chunks"]
                understanding_payload["skipped_chunks"] = compress_meta["skipped_chunks"]
                understanding_payload["child_quotes"] = child_quotes
            voice.understanding = understanding_payload

    # 언어 샘플 스냅샷(lang_core) — 원문 transcript 기준, 보호자 비노출. 실패해도 잡을 죽이지 않는다.
    if voice is not None and voice.transcript:
        snapshot_safely(db, child, voice, snapshot_fn)

    # 주인공 자동 선정 — 그림·발화·Bible을 모두 본 뒤 한 번만 결정한다.
    # 실패해도 잡을 죽이지 않는다(주인공 없이 기존 흐름 그대로 진행).
    protagonist_dict = None
    try:
        pick = await choose_protagonist_fn(
            analyses,
            bible_characters=bible_characters,
            speech=intent,
            child_age=age,
            router=router,
            db=db,
            text=(speech_source if voice is not None else None),
        )
        protagonist_dict = pick.to_dict()
        logger.info(
            "주인공 선정: %s (source=%s, confidence=%.2f) — %s",
            pick.suggested_name,
            pick.source,
            float(pick.confidence or 0.0),
            pick.reason,
        )

        # Bible에 없던 주인공이면 등록한다(동명이 있으면 그 캐릭터를 재사용)
        if pick.source != "bible" and (pick.suggested_name or "").strip():
            try:
                # 보통명사·부사가 캐릭터 이름으로 등록되는 것을 막는 최종 가드
                species = (
                    (pick.immutable or {}).get("species")
                    if isinstance(pick.immutable, dict)
                    else None
                )
                safe_name = sanitize_character_name(pick.suggested_name, species)
                if safe_name is None:
                    logger.info(
                        "보통명사 이름 '%s' — Bible 등록 생략(이름 없는 등장인물로 처리)",
                        pick.suggested_name,
                    )
                else:
                    # 캐스트 고정: 그림 분석이 추측한 이름(vision)은 캐스트에 자동 등록하지 않는다.
                    # 아이가 직접 말한 이름(speech)·프리셋만 즉시 등록된다.
                    origin = PROTAGONIST_SOURCE_TO_ORIGIN.get(pick.source, "vision")
                    if not is_registerable_origin(origin):
                        logger.info(
                            "그림 분석이 추측한 이름 '%s'(source=%s) — 캐스트 자동 등록 생략",
                            safe_name,
                            pick.source,
                        )
                    else:
                        bible = get_or_create_bible(db, child.id)
                        existing = find_character_by_name(db, bible, safe_name)
                        if existing is None:
                            source_artwork_id = (
                                artwork.id
                                if (artwork is not None and not pick.needs_visual_generation)
                                else None
                            )
                            create_character(
                                db,
                                bible,
                                name=safe_name,
                                kind=pick.category,
                                immutable=pick.immutable,
                                mutable=pick.mutable,
                                source_artwork_id=source_artwork_id,
                                origin=origin,
                            )
                            logger.info("주인공 Bible 등록: %s (출처=%s)", safe_name, origin)
                        else:
                            logger.info("기존 캐릭터 재사용: %s", existing.name)
            except Exception as exc:
                logger.warning("주인공 Bible 등록 실패 — 건너뜁니다: %s", exc)
    except Exception as exc:
        logger.warning("주인공 선정 실패 — 주인공 없이 진행합니다: %s", exc)

    # TODO(safety_gates): 게이트 로깅 연동
    _add_cost(db, job, cost)
    db.commit()

    return {
        "artwork_id": artwork.id if artwork else None,
        "artwork_ids": [row.id for row in artworks],
        "voice_note_id": voice.id if voice else None,
        "artwork_analysis": dataclasses.asdict(analysis) if analysis is not None else None,
        "artwork_analyses": [dataclasses.asdict(a) for a in analyses],
        "enhanced_count": enhanced_count,
        "speech_intent": speech_dict,
        "transcript": voice.transcript if voice else None,
        "compression": compress_meta,
        "was_compressed": bool(compress_meta and compress_meta.get("was_compressed")),
        "compressed_brief": speech_source if compress_meta else None,
        "child_quotes": child_quotes,
        "protagonist": protagonist_dict,
        "cost_usd": cost,
    }


def _lesson_inputs_from_options(options: dict | None) -> tuple[list, str]:
    """이번 책 한정 교훈 설정을 (lesson_tags, lesson_custom)으로 꺼낸다(없으면 ([], ""))."""
    lesson = (options or {}).get("lesson")
    if not isinstance(lesson, dict):
        return [], ""

    tags = []
    if isinstance(lesson.get("tags"), list):
        tags = [str(t).strip() for t in lesson["tags"] if str(t).strip()]
        tags = tags[:3]

    custom = ""
    if isinstance(lesson.get("custom"), str):
        custom = lesson["custom"].strip()

    if not tags and not custom:
        return [], ""

    return tags, custom


def _outline_inputs_from_options(options: dict | None) -> tuple[list, list]:
    """확정된 아웃라인과 개입을 (outline_chapters, chapter_directives)로 변환한다.

    outline_status가 "confirmed"가 아니거나 챕터가 없으면 ([], [])를 반환해
    기존 자유 생성 경로를 그대로 유지한다.
    """
    opts = options or {}
    if opts.get("outline_status") != "confirmed":
        return ([], [])
    outline = opts.get("outline") or {}
    chapters = outline.get("chapters") if isinstance(outline, dict) else None
    if not chapters or not isinstance(chapters, list):
        return ([], [])
    outline_chapters = []
    for chapter in chapters:
        if not isinstance(chapter, dict):
            continue
        outline_chapters.append({
            "index": chapter.get("index", ""),
            "title": chapter.get("title", ""),
            "summary": chapter.get("summary", ""),
            "beat": chapter.get("beat", ""),
        })
    chapter_directives = []
    for intervention in (opts.get("outline_interventions") or []):
        if not isinstance(intervention, dict):
            continue
        chapter_index = intervention.get("chapter_index")
        if not isinstance(chapter_index, int):
            continue
        choice_label = (intervention.get("choice_label") or "").strip()
        text = (intervention.get("text") or "").strip()
        by = intervention.get("by")
        pieces = []
        if choice_label:
            pieces.append(f"이 대목은 '{choice_label}' 방향으로 전개한다")
        if text:
            pieces.append(f"다음 내용을 반영한다: {text}")
        if not pieces:
            continue
        directive = ". ".join(pieces)
        if by == "parent":
            directive = f"(보조 힌트) {directive}"
        chapter_directives.append({
            "chapter_index": chapter_index,
            "directive": directive,
            "_is_parent": by == "parent",
        })
    chapter_directives.sort(key=lambda x: (x["chapter_index"], x["_is_parent"]))
    for directive in chapter_directives:
        directive.pop("_is_parent")
    return (outline_chapters, chapter_directives)


async def story_handler(
    db: Session,
    job: GenerationJob,
    ctx: dict,
    *,
    router: Optional[LLMRouter] = None,
    generate_story_fn=generate_story,
) -> dict:
    """2단계: 그림/음성 이해 결과 기반 이야기 생성."""
    project, child, profile = _load_bundle(db, job)
    und = ctx["UNDERSTANDING"]

    analysis = ArtworkAnalysis(**und["artwork_analysis"]) if und.get("artwork_analysis") else None
    intent = SpeechIntent(**und["speech_intent"]) if und.get("speech_intent") else None
    analyses = [ArtworkAnalysis(**a) for a in (und.get("artwork_analyses") or [])]
    if not analyses and analysis is not None:
        analyses = [analysis]

    sctx = build_story_context(
        db,
        project=project,
        child=child,
        profile=profile,
        artwork_analysis=analysis,
        speech_intent=intent,
        artwork_analyses=analyses,
        protagonist=und.get("protagonist"),
    )
    outline_chapters, chapter_directives = _outline_inputs_from_options(project.options)
    lesson_tags, lesson_custom = _lesson_inputs_from_options(project.options)
    extra = {}
    if outline_chapters:
        extra = {"outline_chapters": outline_chapters, "chapter_directives": chapter_directives}
    if lesson_tags or lesson_custom:
        extra["lesson_tags"] = lesson_tags
        extra["lesson_custom"] = lesson_custom
    db.commit()   # 이야기 생성(LLM) 대기 전에 트랜잭션을 닫는다
    draft, res = await generate_story_fn(
        db, router or get_router(), sctx, child_nickname=child.nickname, **extra
    )

    _add_cost(db, job, res.cost_usd)
    db.commit()

    return {
        "draft": draft.to_dict(),
        "story_context": sctx.to_dict(),
        "model": res.model,
        "cost_usd": res.cost_usd,
    }


async def validate_handler(
    db: Session,
    job: GenerationJob,
    ctx: dict,
    *,
    router: Optional[LLMRouter] = None,
    validate_and_fix_fn=validate_and_fix,
) -> dict:
    """3단계: 이야기 검증 및 수정 루프 후 Story/StoryPage 영속화."""
    project, child, profile = _load_bundle(db, job)
    draft = StoryDraft.from_llm_json(ctx["STORY"]["draft"])
    sctx = StoryContext(**ctx["STORY"]["story_context"])

    grade = grade_for_age(sctx.child.get("age_years", 5))
    db.commit()   # 검증 루프(LLM) 대기 전에 트랜잭션을 닫는다
    gate, final_draft = await generation_gate(
        db,
        router or get_router(),
        draft,
        sctx,
        grade=grade,
        max_rewrites=2,
        child_nickname=child.nickname,
        validate_fn=validate_and_fix_fn,
        salvage=True,
    )

    validation_report = gate.report or {}
    rewrites = gate.rewrites
    passed = gate.passed

    if not passed:
        violations = list(gate.violations)
        if has_critical_safety_violation(violations):
            # 안전 축 critical — 타협 없이 즉시 중단
            gate.action = ACTION_BLOCK
            log_gate_result(db, gate, child_id=child.id, job_id=job.id)
            db.commit()
            raise PipelineInputError(
                "안전 기준 위반으로 생성을 중단했습니다",
                error_code="SAFETY_BLOCKED",
                detail={
                    "violations": violations,
                    "axis_scores": validation_report.get("axis_scores", {}),
                    "rewrites": rewrites,
                },
            )
        # 구제(salvage): 검증 불합격이지만 폐기하지 않고 부모 검토로 넘긴다
        gate.action = ACTION_PARENT_REVIEW
        log_gate_result(db, gate, child_id=child.id, job_id=job.id)
        job.error_detail = {
            "step": "VALIDATE",
            "salvaged": True,
            "reason": "검증 불합격 — 폐기하지 않고 부모 검토로 넘김",
            "violations": violations,
            "axis_scores": validation_report.get("axis_scores", {}),
            "rewrites": rewrites,
        }

    if final_draft is None:
        raise RuntimeError("검증 실패 후 저장할 초안이 없습니다")

    force_review = not passed

    # 기존 Story 삭제 (멱등 재실행)
    existing = db.query(Story).filter(Story.project_id == project.id).first()
    if existing:
        db.query(StoryPage).filter(
            StoryPage.story_id == existing.id
        ).delete()
        db.delete(existing)
        db.flush()

    story = Story(
        project_id=project.id,
        title=final_draft.title,
        synopsis=final_draft.synopsis,
        full_text="\n".join(p["text"] for p in final_draft.pages),
        language=profile.language or "ko",
        validator_report=validation_report,
        validator_passed=passed,
        rewrite_count=rewrites,
        llm_model=ctx["STORY"].get("model"),
    )
    db.add(story)
    db.flush()

    for p in final_draft.pages:
        db.add(
            StoryPage(
                story_id=story.id,
                page_no=int(p["page_no"]),
                text=p["text"],
                scene_brief=p.get("illustration_note") or {},
                emotion_tag=(p.get("emotion_tags") or [None])[0],
            )
        )

    # 이야기를 쓴 LLM 이 함께 내놓은 캐릭터 프로필을 Bible 에 등록한다.
    # 등록되지 않은 이름은 characters_in_scene() 이 조용히 걸러내 삽화 프롬프트에서
    # 통째로 사라진다 — 실측으로 12쪽 중 11쪽이 요구한 "나비"가 한 번도 안 들어갔다.
    extra_chars = 0
    try:
        bible = get_or_create_bible(db, child.id)
        for prof in (final_draft.character_profiles or []):
            if not isinstance(prof, dict):
                continue

            name = str(prof.get("name") or "").strip()
            species = str(prof.get("species") or "").strip()
            if not name or not species:
                continue

            # sanitize_character_name 이 "물고기 친구들"을 막지 못하는 것을 실측 확인했다
            if " " in name or name.endswith("들"):
                logger.info("집단 명사로 보임 — 등록 생략 (name=%s)", name)
                continue

            if name == species:
                continue

            safe = sanitize_character_name(name, species)
            if safe is None:
                logger.info("보통명사 이름 — 등록 생략 (name=%s)", name)
                continue

            # characters_in_scene()은 장면의 이름과 Character.name 을 완전일치로 비교한다.
            # 개명하면 다시 조용히 걸러지므로, 개명하느니 등록하지 않는다.
            if safe != name:
                logger.info("이름이 변형됨 — 등록 생략 (name=%s)", name)
                continue

            # 완전 일치면 이미 등록된 것 (주인공은 UNDERSTANDING 이 등록했다)
            if find_character_by_name(db, bible, safe) is not None:
                continue

            # 표기만 다른 같은 인물인지 본다 (폴짝 vs 폴짝이)
            key = _dedupe_key(safe)
            twin = next(
                (c for c in db.query(Character).filter(
                    Character.story_bible_id == bible.id,
                    Character.status == "active",
                ).all() if _dedupe_key(c.name) == key),
                None,
            )
            if twin is not None:
                if not twin.ref_image_s3_keys:
                    # 아직 어떤 책에도 쓰이지 않은 캐릭터다. 이야기 표기로 맞춘다 —
                    # characters_in_scene()이 장면 이름과 완전일치로 비교하므로
                    # Bible 이름이 이야기와 같아야 삽화 프롬프트에 들어간다.
                    old_name = twin.name
                    twin.name = safe
                    db.add(twin)
                    db.flush()
                    logger.info("중복 캐릭터 개명: %s → %s", old_name, safe)
                else:
                    # 이미 시트가 있는 = 다른 책에 쓰인 캐릭터다. 정체성을 흔들지 않는다.
                    logger.info(
                        "기존 캐릭터와 유사 — 등록 생략 (name=%s, 기존=%s)", safe, twin.name
                    )
                continue

            color = prof.get("color")
            if not isinstance(color, str) or not color.strip():
                color = None

            category = classify_label(species)
            immutable, mutable = personification_traits(
                category, species, [color] if color else None
            )
            create_character(
                db,
                bible,
                name=safe,
                kind=category,
                immutable=immutable,
                mutable=mutable,
                origin=ORIGIN_SPEECH,
            )
            logger.info("조연 Bible 등록: %s (종족=%s, 색=%s)", safe, species, color)
            extra_chars += 1
    except Exception as exc:
        logger.warning("조연 등록 실패 — 건너뜁니다: %s", exc)

    db.commit()

    return {
        "story_id": story.id,
        "page_count": len(final_draft.pages),
        "extra_characters": extra_chars,
        "rewrite_count": rewrites,
        "passed": bool(passed),
        "draft": final_draft.to_dict(),
        "force_review": force_review,
        "violations": list(gate.violations),
    }


async def illustration_handler(
    db: Session,
    job: GenerationJob,
    ctx: dict,
    *,
    storage: Optional[Storage] = None,
    gen_fn=generate_image,
    sheet_from_artwork_fn=generate_sheet_from_artwork,
    max_images: int | None = None,   # None이면 실제 페이지 수로 계산
) -> dict:
    """4단계: 캐릭터 시트(없으면 생성) + 페이지 삽화 생성 (preview 티어)."""
    storage = storage or get_storage()
    project, child, _ = _load_bundle(db, job)

    story = (
        db.query(Story)
        .filter(Story.project_id == project.id)
        .first()
    )
    if story is None:
        raise RuntimeError("검증된 이야기가 없어 삽화를 생성할 수 없습니다")

    pages = (
        db.query(StoryPage)
        .filter(StoryPage.story_id == story.id)
        .order_by(StoryPage.page_no.asc())
        .all()
    )

    bible = get_or_create_bible(db, child.id)
    characters = (
        db.query(Character)
        .filter(Character.story_bible_id == bible.id, Character.status == "active")
        .all()
    )

    artwork_rows = (
        db.query(Artwork)
        .filter(Artwork.project_id == project.id, Artwork.deleted_at.is_(None))
        .order_by(Artwork.created_at.asc(), Artwork.id.asc())
        .limit(MAX_ARTWORKS)
        .all()
    )
    artwork_by_id = {row.id: row for row in artwork_rows}

    mode = resolve_artwork_mode((project.options or {}).get("artwork_mode"))
    extra_ref_keys = [
        key for key in (artwork_style_ref_key(row, mode) for row in artwork_rows) if key
    ]

    # 외부 이미지 API 대기 구간에 트랜잭션을 열어두지 않는다(락 보유 시간 최소화)
    gen_fn = _release_lock_before(db, gen_fn)
    sheet_from_artwork_fn = _release_lock_before(db, sheet_from_artwork_fn)
    db.commit()   # 루프 진입 전에 열린 트랜잭션 정리

    # 예산은 실제 페이지 수에 시트 몫을 더해 잡는다 — 고정 상수로는 12/16/20 세 옵션을 다 못 덮는다
    # 시트가 필요한 캐릭터 수를 세어 넘긴다 — 시트는 캐릭터당 3장이라 조연이 늘면 예산도 커진다
    # 미리보기 — 이야기·장면·화풍만 빠르게 확인한다. 캐릭터 시트도, 참조도 쓰지 않는다.
    # 쪽당 12초(정식 217초)지만 캐릭터가 쪽마다 달라진다(실측). 정식 생성은 kind=full 이다.
    preview_only = (getattr(job, "kind", "full") or "full") == "preview"

    needs_sheets = 0 if preview_only else sum(1 for c in characters if not c.ref_image_s3_keys)
    # 원화와 연결되지 않은 채 시트가 필요한 캐릭터 수 — 1명일 때만 임의 원화 폴백을 허용한다
    unlinked_sheet_targets = sum(
        1 for c in characters if not c.ref_image_s3_keys and not c.source_artwork_id
    )
    effective_max_images = (
        max_images if max_images is not None
        else image_budget_for(len(pages), needs_sheets)
    )
    budget = ImageBudget(effective_max_images)
    sheet_count = 0

    # 발화로만 존재하는 주인공(그림에 참조가 없음)은 텍스트 기반 시트로 만들어야 한다
    protagonist = (ctx.get("UNDERSTANDING") or {}).get("protagonist") or {}
    if not isinstance(protagonist, dict):
        protagonist = {}
    protagonist_needs_visual = bool(protagonist.get("needs_visual_generation"))
    protagonist_name = str(protagonist.get("suggested_name") or "").strip()

    for c in characters:
        if preview_only or c.ref_image_s3_keys:
            continue
        # 아이 그림 속 캐릭터를 주인공 외형으로 고정 — 연관 원화가 있으면 그림 기반 시트 우선.
        # 연관이 없을 때의 폴백은 "시트가 필요한 캐릭터가 한 명뿐"일 때로 제한한다.
        # 여럿이면 누가 그 그림의 주인인지 알 수 없고, 예전에는 모두에게 artwork_rows[0] 을
        # 붙여 서로 무관한 캐릭터가 같은 시트를 받았다 — 보라 용 '핑핑'이 달 그림에서
        # 노란 초승달 시트를 받아 정체성을 잃었다(5명이 전부 달·해가 됐다).
        # 모호하면 canonical_desc 로 그리는 텍스트 경로가 정체성·배경 모두 안전하다.
        source = artwork_by_id.get(c.source_artwork_id)
        if source is None and unlinked_sheet_targets == 1:
            source = artwork_rows[0] if artwork_rows else None
        if (
            protagonist_needs_visual
            and protagonist_name
            and str(c.name or "").strip() == protagonist_name
        ):
            # 참조할 원화가 없는 주인공 — 텍스트 기반 캐릭터 시트 경로로 보낸다
            source = None
        if source is not None:
            try:
                await sheet_from_artwork_fn(
                    db, storage, c, source, child_id=child.id, budget=budget
                )
                sheet_count += 1
                db.commit()   # 시트 한 건 끝날 때마다 커밋
                continue
            except EnhanceFailedError as exc:
                logger.warning("원화 기반 시트 실패 — 텍스트 시트로 폴백 (character=%s): %s", c.id, exc)
        await generate_character_sheet(
            db, storage, c, child_id=child.id, budget=budget, gen=gen_fn
        )
        sheet_count += 3
        db.commit()   # 캐릭터 한 명 끝날 때마다 커밋 — 락을 길게 물지 않는다

    style_fp = (ctx["UNDERSTANDING"].get("artwork_analysis") or {}).get(
        "style_fingerprint"
    )
    if not style_fp:
        # 그림 무입력 경로: Story 단계가 채운 기본 스타일(따뜻한 수채)로 폴백
        style_fp = (
            ((ctx.get("STORY", {}).get("story_context") or {}).get("artwork_analysis") or {})
            .get("style_fingerprint")
        )

    def _render(page):
        return render_page_illustration(
            storage,
            page,
            characters,
            style_fp,
            child_id=child.id,
            budget=budget,
            preview=True,
            extra_ref_keys=extra_ref_keys,
            gen=gen_fn,
        )

    two_stage = get_settings().illust_backend == "gpu2" and not preview_only

    if preview_only:
        # 참조가 없어 GPU 대기가 짧다 — 백엔드 동시성 규칙을 그대로 따른다.
        rendered = None
    elif two_stage:
        # 두 모델이 48GB 카드에 함께 안 올라간다. 책 단위로 1단 전량 → 교체 1회 → 2단 전량.
        # 페이지마다 바꾸면 적재 40초가 24회 붙어 20분이 그냥 날아간다.
        await gpu_load_model("qwen")
        stage1_results = []
        for page in pages:
            try:
                stage1_results.append(await render_page_stage1(
                    storage, page, characters, budget=budget, extra_ref_keys=extra_ref_keys))
            except GpuBackendUnavailableError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.error("페이지 %s 1단 실패 — 건너뜁니다: %s", page.page_no, exc)
        await gpu_load_model("flux")
        rendered = []
        for st1 in stage1_results:
            try:
                rendered.append(await render_page_stage2(
                    st1, style_fp, child_id=child.id, preview=True))
            except GpuBackendUnavailableError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.error("페이지 %s 2단 실패 — 건너뜁니다: %s", st1["page"].page_no, exc)
        # 1단에서 빠진 페이지가 있으면 pages 와 길이가 어긋난다. 결과 자체로 순회한다.
        pages_to_save = [r["page"] for r in rendered]
        if pages and not rendered:
            # 전멸을 done 으로 내보내면 그림 0장인 책이 성공으로 나가고 LAYOUT 이 뒤늦게 터진다.
            # 실제로 style_fragment 오타 하나로 12쪽이 전멸했는데 이 단계는 done 이었다.
            raise IllustrationError(
                f"2단 구성이 {len(pages)}쪽 전부 실패했다 — 로그의 1단/2단 실패 사유를 볼 것")
    elif image_concurrency() > 1:
        # 페이지 삽화 생성은 외부 이미지 API 대기가 대부분이라 동시에 띄운다.
        # 동시 호출 수는 render 안의 세마포어(IMAGE_CONCURRENCY)가 제한한다.
        # 직렬 루프 시절 실측이 책 1권당 387~1172초였다.
        rendered = await asyncio.gather(
            *[_render(page) for page in pages], return_exceptions=True
        )
    else:
        # 동시성 1(GPU)에서는 한꺼번에 띄워도 세마포어 앞에 줄만 선다.
        # 한 장씩 그려 곧바로 커밋하면 진행률이 실제 진척을 따라가고,
        # 도중에 끊겨도 앞서 그린 페이지는 남는다.
        rendered = None
    if not two_stage:
        pages_to_save = pages

    # DB 쓰기는 직렬 — SQLite writer는 하나뿐이고 세션도 태스크 간 공유가 불가능하다
    saved_count = 0
    for idx, page in enumerate(pages_to_save):
        if rendered is not None:
            result = rendered[idx]
        else:
            try:
                result = await (
                    render_page_text_only(
                        page, characters, style_fp, child_id=child.id, budget=budget,
                        preview=True, gen=gen_fn)
                    if preview_only else _render(page)
                )
            except Exception as exc:   # noqa: BLE001 - 아래에서 종류별로 가른다
                result = exc

        if isinstance(result, Exception):
            if isinstance(result, GpuBackendUnavailableError):
                # 백엔드가 내려간 것은 이 페이지의 문제가 아니다.
                # 그림 없는 책을 성공으로 내보내지 않고 작업을 세운다.
                raise result
            logger.error(
                "페이지 %s 삽화 생성 실패 — 건너뜁니다: %s",
                page.page_no,
                result,
            )
            continue

        persist_page_illustration(db, storage, result)
        db.commit()   # 페이지 한 장마다 커밋 — 삽화 단계 전체를 한 트랜잭션으로 묶지 않는다

        saved_count += 1

        # 페이지 단위 진행률 — 단계 통짜(0.45→0.75)로는 몇 분간 막대가 멈춘 것처럼 보인다.
        # 이벤트 발행 실패가 삽화 생성을 죽이면 안 되므로 조용히 삼킨다.
        if len(pages_to_save) > 0:
            try:
                await get_event_bus().publish(
                    JobEvent(
                        job_id=job.id,
                        status="ILLUSTRATION",
                        step="ILLUSTRATION",
                        progress=0.45 + 0.30 * (saved_count / len(pages_to_save)),
                        message=f"그림 {saved_count}/{len(pages_to_save)}장 완성",
                    )
                )
            except Exception:
                pass

    # gpt-image-1 low 1024x1024 근사 비용
    cost = budget.spent * 0.011
    _add_cost(db, job, cost)
    db.commit()

    return {
        "story_id": story.id,
        "illustration_count": saved_count,
        "sheet_count": sheet_count,
        "images_spent": budget.spent,
        "image_budget": budget.max_images,
        "cost_usd": cost,
    }


async def layout_handler(
    db: Session,
    job: GenerationJob,
    ctx: dict,
    *,
    storage: Optional[Storage] = None,
) -> dict:
    """5단계: 표지 + 원화 페이지 + 본문 페이지 조판."""
    storage = storage or get_storage()
    project, child, _ = _load_bundle(db, job)

    story = (
        db.query(Story)
        .filter(Story.project_id == project.id)
        .first()
    )
    if story is None:
        raise RuntimeError("이야기가 없어 레이아웃을 진행할 수 없습니다")

    pages = (
        db.query(StoryPage)
        .filter(StoryPage.story_id == story.id)
        .order_by(StoryPage.page_no.asc())
        .all()
    )

    age = age_from_birth(child.birth_year_month)
    stage = dev_stage(age)

    artwork_rows = (
        db.query(Artwork)
        .filter(Artwork.project_id == project.id, Artwork.deleted_at.is_(None))
        .order_by(Artwork.created_at.asc(), Artwork.id.asc())
        .limit(MAX_ARTWORKS)
        .all()
    )

    mode = resolve_artwork_mode((project.options or {}).get("artwork_mode"))

    artwork_bytes = None
    artwork_payload = []
    for row in artwork_rows:
        # enhance 모드만 보정본을 액자에 넣는다. 원본 파일은 어떤 모드에서도 삭제하지 않는다.
        frame_key = None
        if mode == "enhance":
            frame_key = get_enhanced_key(row)
        try:
            row_bytes = storage.get_bytes(frame_key) if frame_key else storage.get_bytes(row.s3_key_normalized or row.s3_key_original)
        except Exception:
            row_bytes = storage.get_bytes(row.s3_key_normalized or row.s3_key_original)
        if artwork_bytes is None:
            artwork_bytes = row_bytes
        labels = [
            obj.get("label")
            for obj in ((row.understanding or {}).get("objects") or [])
            if isinstance(obj, dict) and obj.get("label")
        ][:3]
        artwork_payload.append({
            "bytes": row_bytes,
            "caption": f"{child.nickname}의 원화",
            "labels": labels,
        })
    artwork = artwork_rows[0] if artwork_rows else None

    pages_with_images = []
    for page in pages:
        ill = (
            db.query(Illustration)
            .filter(
                Illustration.story_page_id == page.id,
                Illustration.is_current == True,  # noqa: E712
            )
            .first()
        )
        if ill is None:
            raise RuntimeError(f"페이지 {page.page_no}의 삽화가 없습니다")
        pages_with_images.append((page, storage.get_bytes(ill.s3_key)))

    db.commit()   # 조판 대기 전에 트랜잭션을 닫는다
    result = await layout_book(
        db,
        storage,
        story=story,
        pages_with_images=pages_with_images,
        artwork_bytes=artwork_bytes,
        artwork_caption=f"{child.nickname}의 원화" if artwork is not None else None,
        artworks=artwork_payload if len(artwork_payload) > 1 else None,
        title=story.title,
        author_line=f"글·그림 {child.nickname}",
        child_id=child.id,
        age_stage=stage,
    )

    db.commit()
    return {"story_id": story.id, **result}


async def audio_handler(
    db: Session,
    job: GenerationJob,
    ctx: dict,
    *,
    storage: Optional[Storage] = None,
    synth_fn=synthesize,
) -> dict:
    """6단계: 페이지별 TTS 오디오 생성."""
    storage = storage or get_storage()
    project, child, profile = _load_bundle(db, job)

    story = (
        db.query(Story)
        .filter(Story.project_id == project.id)
        .first()
    )
    if story is None:
        raise RuntimeError("이야기가 없어 오디오를 생성할 수 없습니다")

    pages = (
        db.query(StoryPage)
        .filter(StoryPage.story_id == story.id)
        .order_by(StoryPage.page_no.asc())
        .all()
    )

    age = age_from_birth(child.birth_year_month)
    voice_preset = profile.tts_voice_pref or "warm_female"

    # TTS 대기 구간에 트랜잭션을 열어두지 않는다 — 페이지마다 호출 직전에 커밋된다
    synth_fn = _release_lock_before(db, synth_fn)
    db.commit()

    tracks = await synthesize_story(
        db,
        storage,
        pages,
        child_id=child.id,
        voice_preset=voice_preset,
        age=age,
        synth=synth_fn,
    )

    total_chars = sum(len(p.text) for p in pages)
    cost = total_chars / 1000 * 0.015
    _add_cost(db, job, cost)
    db.commit()

    return {
        "track_count": len(tracks),
        "voice_preset": voice_preset,
        "cost_usd": cost,
    }


async def publish_handler(db: Session, job: GenerationJob, ctx: dict) -> dict:
    """7단계: Book 발행 + Bible 스냅샷."""
    project, child, profile = _load_bundle(db, job)
    story = db.query(Story).filter(Story.project_id == project.id).first()
    if story is None:
        raise RuntimeError("이야기가 없어 발행할 수 없습니다")

    layout = ctx["LAYOUT"]
    # 승인 모드가 명시적으로 켜져 있을 때만 부모 검토 대기
    status = "review" if profile.approval_mode else "published"
    # 검증 구제(salvage)된 책은 부모 승인 모드와 무관하게 반드시 부모 검토를 거친다
    if (ctx.get("VALIDATE") or {}).get("force_review"):
        status = "review"

    # 멱등 재실행: 기존 Book 삭제
    existing_book = db.query(Book).filter(Book.project_id == project.id).first()
    if existing_book:
        db.delete(existing_book)
        db.flush()

    book = Book(
        project_id=project.id,
        child_id=child.id,
        series_id=project.series_id,
        title=story.title,
        cover_s3_key=layout["cover_key"],
        page_count=layout["page_count"],
        status=status,
    )
    if status == "published":
        book.published_at = datetime.now(timezone.utc)

    db.add(book)
    db.flush()

    bible = get_or_create_bible(db, child.id)
    candidates = (ctx.get("VALIDATE", {}).get("draft", {}) or {}).get("new_canon_candidates") or []

    updates = []
    for c in candidates:
        if isinstance(c, dict) and c.get("name"):
            patch = (
                c.get("mutable_patch")
                if isinstance(c.get("mutable_patch"), dict)
                else ({"notes": c.get("description")} if c.get("description") else {})
            )
            updates.append({"name": c["name"], "mutable_patch": patch})

    snap = apply_book_updates(db, bible, updates) if updates else snapshot_bible(db, bible)
    book.bible_snapshot_version = snap.version
    project.status = status
    db.commit()

    return {
        "book_id": book.id,
        "status": status,
        "page_count": book.page_count,
        "bible_snapshot_version": snap.version,
    }


def register_all() -> None:
    """7단계 실핸들러 일괄 등록."""
    from app.workers.pipeline import register_handler

    register_handler("UNDERSTANDING", understanding_handler)
    register_handler("STORY", story_handler)
    register_handler("VALIDATE", validate_handler)
    register_handler("ILLUSTRATION", illustration_handler)
    register_handler("LAYOUT", layout_handler)
    register_handler("AUDIO", audio_handler)
    register_handler("PUBLISH", publish_handler)
