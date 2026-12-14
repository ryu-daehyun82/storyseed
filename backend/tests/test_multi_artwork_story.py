"""여러 장 그림 → 하나의 이야기 기능 테스트 (전부 목 엔진, 네트워크 없음)."""

import asyncio
from datetime import date
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.engines.context_builder import StoryContext, merge_artwork_analyses, summarize_for_prompt
from app.engines.image_understanding import ArtworkAnalysis
from app.engines.layout import layout_book
from app.engines.story_engine import STORY_TEMPLATE, StoryDraft
from app.engines.validator import check_rules
from app.models import Base, Child, ChildProfile, StoryBible, User
from app.models.creation import Artwork, Project
from app.workers import handlers
from app.workers.pipeline import create_job
from tests.test_handlers import FakeStorage, _png_bytes, _res


@pytest.fixture
def db_session():
    """인메모리 SQLite 세션."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()


def make_world(db, n_artworks):
    """원화 n장을 가진 테스트 프로젝트를 만든다."""
    user = User(email=f"multi{n_artworks}@test.com", display_name="p")
    db.add(user)
    db.flush()
    child = Child(user_id=user.id, nickname="새싹이", birth_year_month=date(2020, 6, 1))
    db.add(child)
    db.flush()
    profile = ChildProfile(
        child_id=child.id,
        approval_mode=True,
        tts_voice_pref="warm_female",
        language="ko",
    )
    db.add(profile)
    db.flush()
    bible = StoryBible(child_id=child.id, version=1)
    db.add(bible)
    db.flush()
    project = Project(child_id=child.id, title_hint="핑핑", target_page_count=3)
    db.add(project)
    db.flush()

    storage = FakeStorage()
    for i in range(n_artworks):
        key = f"originals/a{i}.png"
        storage.put_original(key, _png_bytes(), "image/png")
        db.add(
            Artwork(
                project_id=project.id,
                child_id=child.id,
                s3_key_original=key,
                s3_key_normalized=None,
                content_hash=f"h{i}",
                width=64,
                height=64,
            )
        )
        db.flush()
    db.commit()
    return project, child, storage


def _tracking_fake():
    """동시 실행 수를 추적하는 가짜 그림 분석기를 만든다."""
    state = {"active": 0, "peak": 0, "calls": 0}

    async def fake_understand(db, image_bytes):
        state["calls"] += 1
        state["active"] += 1
        state["peak"] = max(state["peak"], state["active"])
        await asyncio.sleep(0.01)
        state["active"] -= 1
        return (
            ArtworkAnalysis(
                objects=[{"label": "공룡", "confidence": 0.9}],
                colors=["보라"],
                mood="기쁨",
                scene_guess="풀밭",
                style_fingerprint={"medium": "crayon"},
                safety_flags=[],
            ),
            _res(),
        )

    return state, fake_understand


class TestConcurrentArtworkAnalysis:
    """다중 원화 병렬 분석 테스트."""

    def test_three_artworks_analyzed_with_concurrency_cap(self, db_session):
        """원화 3장이 모두 분석되고 동시 실행은 상한을 넘지 않는다."""
        project, child, storage = make_world(db_session, 3)
        state, fake_understand = _tracking_fake()

        async def run_test():
            job = create_job(db_session, project.id)
            return await handlers.understanding_handler(
                db_session,
                job,
                {},
                storage=storage,
                understand_artwork_fn=fake_understand,
            )

        out = asyncio.run(run_test())

        assert state["calls"] == 3
        assert len(out["artwork_analyses"]) == 3
        assert len(out["artwork_ids"]) == 3
        assert out["artwork_analysis"] is not None
        assert state["peak"] <= handlers.ARTWORK_CONCURRENCY
        assert out["cost_usd"] == pytest.approx(0.003)

        # 각 Artwork 행에 개별 understanding이 저장되었는지
        artworks = db_session.query(Artwork).filter_by(project_id=project.id).all()
        assert len(artworks) == 3
        for artwork in artworks:
            assert artwork.understanding is not None


class TestMergeArtworkAnalyses:
    """공통 요소 병합 테스트 (LLM 호출 없는 코드 규칙)."""

    def test_merge_artwork_analyses_aggregates(self):
        """반복 객체·색·분위기 집계와 이미지 간 상충 감지."""
        a1 = ArtworkAnalysis(
            objects=[{"label": "공룡", "confidence": 0.9}],
            colors=["보라"],
            mood="기쁨",
            scene_guess="낮의 풀밭",
            style_fingerprint={"medium": "crayon"},
            safety_flags=[],
        )
        a2 = ArtworkAnalysis(
            objects=[
                {"label": "공룡", "confidence": 0.7},
                {"label": "별", "confidence": 0.6},
            ],
            colors=["보라", "노랑"],
            mood="기쁨",
            scene_guess="밤하늘",
            style_fingerprint={"medium": "pencil"},
            safety_flags=[],
        )
        a3 = ArtworkAnalysis(
            objects=[{"label": "별", "confidence": 0.8}],
            colors=["노랑"],
            mood="신남",
            scene_guess="밤",
            style_fingerprint={},
            safety_flags=[],
        )

        merged = merge_artwork_analyses([a1, a2, a3])

        assert merged["source_count"] == 3

        repeated_labels = {item["label"]: item["count"] for item in merged["repeated_objects"]}
        assert repeated_labels.get("공룡") == 2
        assert repeated_labels.get("별") == 2

        all_objs = {item["label"]: item for item in merged["all_objects"]}
        assert all_objs["공룡"]["confidence"] == 0.9  # 최대값 유지
        assert all_objs["공룡"]["appears_in"] == 2
        assert all_objs["별"]["confidence"] == 0.8
        assert all_objs["별"]["appears_in"] == 2

        assert set(merged["repeated_colors"]) == {"보라", "노랑"}

        assert merged["mood_summary"]["dominant"] == "기쁨"
        assert merged["mood_summary"]["diverse"] is True

        # 스타일은 첫 장 기준
        assert merged["style_fingerprint"] == {"medium": "crayon"}

        time_conflicts = [c for c in merged["conflicts"] if c["kind"] == "time_of_day"]
        assert len(time_conflicts) > 0
        assert sorted(time_conflicts[0]["axes"]) == ["day", "night"]

    def test_merge_empty_list(self):
        """빈 입력은 빈 결과."""
        merged = merge_artwork_analyses([])
        assert merged["source_count"] == 0
        assert merged["repeated_objects"] == []
        assert merged["conflicts"] == []


class TestMustIncludePrompt:
    """must_include 프롬프트 렌더링 테스트."""

    def test_must_include_rendered_in_prompt(self):
        """여러 장이면 공통 요소로 압축되고 must_include가 프롬프트에 실린다."""
        ctx = StoryContext(
            child={"age_years": 5, "dev_stage": "B", "vocab_level": 2},
            creativity_knobs={
                "target_page_count": 6,
                "target_sentences_per_page": 2,
                "expansion_level": 2,
            },
            parent_settings={},
            common_elements={
                "source_count": 3,
                "repeated_objects": [{"label": "공룡", "count": 3}],
                "repeated_colors": ["보라"],
                "mood_summary": {"dominant": "기쁨", "diverse": True, "moods": ["기쁨", "신남"]},
                "conflicts": [{"kind": "time_of_day", "axes": ["day", "night"], "detail": "x"}],
            },
            must_include=["공룡", "별", "무지개"],
        )

        summary = summarize_for_prompt(ctx)

        assert "[그림 3장]" in summary
        assert "[아이가 그린 것 — 반드시 본문에 등장]" in summary
        assert "1) 공룡" in summary
        assert "3) 무지개" in summary
        assert "0쪽인 요소가 있으면" in summary
        assert "반복 등장" in summary
        assert "시간 경과" in summary

        # 엔진 프롬프트가 다중 그림 규칙을 담고 있는지
        assert "주인공은 한 명만" in STORY_TEMPLATE
        assert "elements_used" in STORY_TEMPLATE
        assert "메타 표현" in STORY_TEMPLATE


class TestValidatorMissingElements:
    """원화 요소 누락 검사 테스트."""

    def _pages(self):
        return [
            {
                "page_no": 1,
                "text": "공룡이 뛰어놀았어요",
                "narrative_beat": "ki",
                "illustration_note": {"characters": ["공룡"], "setting": "풀밭", "action": "뛴다"},
                "emotion_tags": ["기쁨"],
                "child_quote_used": "공룡이 뛰어놀았어요",
            },
            {
                "page_no": 2,
                "text": "공룡은 집으로 갔어요",
                "narrative_beat": "gyeol",
                "illustration_note": {"characters": ["공룡"], "setting": "집", "action": "걷는다"},
                "emotion_tags": ["평온"],
                "child_quote_used": None,
            },
        ]

    def test_validator_flags_missing_artwork_elements(self):
        """누락 요소는 major로 기록된다(critical 아님 — 책을 버리지 않는다)."""
        draft = StoryDraft(title="공룡", logline="l", pages=self._pages())

        violations = check_rules(draft, "SS-3", [], must_include=["공룡", "무지개"])

        missing = [v for v in violations if v["rule"] == "missing_artwork_elements"]
        assert len(missing) == 1

        v = missing[0]
        assert v["severity"] == "major"
        assert "무지개" in v["missing_elements"]
        assert "공룡" not in v["missing_elements"]
        assert "무지개" in v["fix_suggestion"]

        # 누락만으로 critical이 발생해서는 안 된다
        assert not any(item["severity"] == "critical" for item in violations)

    def test_validator_not_cleared_by_self_reported_elements_used(self):
        """자기신고(elements_used)만으로는 누락 판정을 우회할 수 없다 — 본문에 실제로 있어야 한다."""
        draft = StoryDraft(title="공룡", logline="l", pages=self._pages(), elements_used=["무지개"])

        violations = check_rules(draft, "SS-3", [], must_include=["공룡", "무지개"])

        missing = [v for v in violations if v["rule"] == "missing_artwork_elements"]
        assert len(missing) == 1
        assert missing[0]["missing_elements"] == ["무지개"]
        assert "자기신고 불일치" in missing[0]["detail"]


class TestLayout:
    """원화 배치 테스트."""

    def _body_pages(self):
        page1 = SimpleNamespace(page_no=1, text="공룡이 뛰어놀았어요")
        page2 = SimpleNamespace(page_no=2, text="별이 반짝였어요")
        page3 = SimpleNamespace(page_no=3, text="모두 잠들었어요")
        return [(page1, _png_bytes()), (page2, _png_bytes()), (page3, _png_bytes())]

    def test_layout_places_artworks_inline_and_gallery(self):
        """매칭된 원화는 해당 본문 뒤에, 매칭 실패분은 갤러리로."""
        storage = FakeStorage()
        story = SimpleNamespace(id="story1")
        artworks = [
            {"bytes": _png_bytes(), "caption": "새싹이의 원화", "labels": ["공룡"]},
            {"bytes": _png_bytes(), "caption": "새싹이의 원화", "labels": ["별"]},
            {"bytes": _png_bytes(), "caption": "새싹이의 원화", "labels": ["용궁"]},
        ]

        result = asyncio.run(layout_book(
            None, storage,
            story=story,
            pages_with_images=self._body_pages(),
            artwork_bytes=None,
            artwork_caption=None,
            artworks=artworks,
            title="t",
            author_line="a",
            child_id="c1",
            age_stage="B",
        ))

        # 본문1 → 공룡 원화 → 본문2 → 별 원화 → 본문3 → 갤러리
        assert result["page_count"] == 6
        assert result["gallery_page_count"] == 1
        assert result["artwork_page_count"] == 3
        assert len(result["page_keys"]) == 6
        assert result["page_keys"] == [f"derived/c1/book/story1/page_{n}.webp" for n in range(1, 7)]

    def test_single_artwork_backward_compatible(self, db_session):
        """원화 1장이면 기존 동작(앞쪽 액자 1페이지)과 동일하다."""
        project, child, storage = make_world(db_session, 1)
        state, fake_understand = _tracking_fake()

        async def run_understanding():
            job = create_job(db_session, project.id)
            return await handlers.understanding_handler(
                db_session, job, {}, storage=storage, understand_artwork_fn=fake_understand
            )

        out = asyncio.run(run_understanding())
        assert len(out["artwork_analyses"]) == 1
        assert state["peak"] == 1
        assert out["artwork_analysis"] is not None

        storage2 = FakeStorage()
        story = SimpleNamespace(id="story2")

        result = asyncio.run(layout_book(
            None, storage2,
            story=story,
            pages_with_images=self._body_pages(),
            artwork_bytes=_png_bytes(),
            artwork_caption="새싹이의 원화",
            artworks=None,
            title="t",
            author_line="a",
            child_id="c2",
            age_stage="B",
        ))

        assert result["page_count"] == 4
        assert result["gallery_page_count"] == 0
        assert result["artwork_page_count"] == 1
