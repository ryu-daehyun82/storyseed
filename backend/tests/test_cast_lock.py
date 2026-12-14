"""캐스트 고정 — 캐릭터 출처(origin)별 Bible 자동 등록 정책 테스트."""

import uuid
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, User, Child, StoryBible, Character
from app.services import bible_service


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()


@pytest.fixture
def child(db_session):
    user = User(email=f"p_{uuid.uuid4().hex[:8]}@test.com", display_name="p")
    db_session.add(user)
    db_session.flush()
    c = Child(user_id=user.id, nickname="새싹이", birth_year_month=date(2020, 6, 1))
    db_session.add(c)
    db_session.commit()
    return c


class TestOriginGate:
    """origin 값에 따른 자동 등록 게이트를 검증한다."""

    def test_vision_is_not_registerable(self):
        """vision 출처는 자동 등록이 차단되어야 한다."""
        assert bible_service.is_registerable_origin("vision") is False

    @pytest.mark.parametrize("origin", ["speech", "manual", "preset"])
    def test_allowed_origins_are_registerable(self, origin):
        """speech, manual, preset 출처는 자동 등록 가능해야 한다."""
        assert bible_service.is_registerable_origin(origin) is True

    @pytest.mark.parametrize("origin", [None, ""])
    def test_none_and_empty_string_are_registerable_for_backward_compatibility(self, origin):
        """None 과 빈 문자열은 하위호환을 위해 등록 가능해야 한다."""
        assert bible_service.is_registerable_origin(origin) is True

    def test_unknown_origin_is_not_registerable(self):
        """알 수 없는 origin 값은 자동 등록 불가여야 한다."""
        assert bible_service.is_registerable_origin("unknown") is False


class TestVisionOriginBlocked:
    """vision 출처 캐릭터는 Bible 캐스트에 들어가면 안 됨을 검증한다."""

    def test_register_new_characters_blocks_vision_origin(self, db_session, child):
        """vision origin 등록 시 후보는 무시되고 캐스트에도 남지 않아야 한다."""
        bible = bible_service.get_or_create_bible(db_session, child.id)
        created = bible_service.register_new_characters(
            db_session,
            bible,
            [{"name": "붕붕이", "kind": "vehicle", "immutable": {"species": "비행기"}, "mutable": {}}],
            origin=bible_service.ORIGIN_VISION,
        )
        context = bible_service.load_bible_context(db_session, child.id)

        assert created == []
        assert all(char["name"] != "붕붕이" for char in context["characters"])

    def test_artwork_maps_to_vision_and_is_not_registerable(self):
        """handlers의 artwork 매핑은 vision 이어야 하며 등록 불가여야 한다."""
        from app.workers.handlers import PROTAGONIST_SOURCE_TO_ORIGIN

        assert PROTAGONIST_SOURCE_TO_ORIGIN["artwork"] == "vision"
        assert bible_service.is_registerable_origin(PROTAGONIST_SOURCE_TO_ORIGIN["artwork"]) is False


class TestSpeechOriginAllowed:
    """speech 출처는 아이가 말한 새 이름을 정상 등록해야 함을 검증한다."""

    def test_speech_registration_creates_active_character_and_cast_includes_it(self, db_session, child):
        """speech origin 등록 시 캐릭터가 생성되고 cast context에도 포함되어야 한다."""
        bible = bible_service.get_or_create_bible(db_session, child.id)
        created = bible_service.register_new_characters(
            db_session,
            bible,
            [{"name": "토토", "kind": "friend", "immutable": {"species": "강아지"}, "mutable": {}}],
            origin=bible_service.ORIGIN_SPEECH,
        )
        context = bible_service.load_bible_context(db_session, child.id)

        assert len(created) == 1
        assert created[0].origin == bible_service.ORIGIN_SPEECH
        assert "토토" in [char["name"] for char in context["characters"]]

    def test_toto_is_registerable_name(self):
        """토토는 보통명사 가드에 걸리지 않는 등록 가능 이름이어야 한다."""
        assert bible_service.is_registerable_name("토토") is True

    def test_handlers_speech_sources_map_to_speech_and_are_registerable(self):
        """speech 계열 source는 speech origin으로 매핑되고 등록 가능해야 한다."""
        from app.workers.handlers import PROTAGONIST_SOURCE_TO_ORIGIN

        assert PROTAGONIST_SOURCE_TO_ORIGIN["speech"] == "speech"
        assert PROTAGONIST_SOURCE_TO_ORIGIN["speech_implicit"] == "speech"
        assert bible_service.is_registerable_origin(PROTAGONIST_SOURCE_TO_ORIGIN["speech"]) is True
        assert bible_service.is_registerable_origin(PROTAGONIST_SOURCE_TO_ORIGIN["speech_implicit"]) is True


class TestManualOriginAllowed:
    """manual 출처 캐릭터는 항상 허용되어야 한다."""

    def test_create_character_with_manual_origin_is_active_and_in_cast(self, db_session, child):
        """manual origin으로 만든 캐릭터는 active 상태로 캐스트에 포함되어야 한다."""
        bible = bible_service.get_or_create_bible(db_session, child.id)
        character = bible_service.create_character(
            db_session,
            bible,
            name="달래",
            kind="object",
            immutable={},
            mutable={},
            origin=bible_service.ORIGIN_MANUAL,
        )
        context = bible_service.load_bible_context(db_session, child.id)

        assert character.origin == bible_service.ORIGIN_MANUAL
        assert character.status == "active"
        assert "달래" in [char["name"] for char in context["characters"]]

    def test_create_character_default_origin_is_manual(self, db_session, child):
        """create_character의 기본 origin은 manual 이어야 한다."""
        bible = bible_service.get_or_create_bible(db_session, child.id)
        character = bible_service.create_character(
            db_session,
            bible,
            name="별이",
            kind="object",
            immutable={},
            mutable={},
        )

        assert character.origin == bible_service.ORIGIN_MANUAL


class TestLegacyCharactersStayInCast:
    """legacy 캐릭터는 vision 이 아니므로 cast에서 빠지면 안 됨을 검증한다."""

    def test_legacy_active_characters_remain_in_cast(self, db_session, child):
        """legacy active 캐릭터 6개는 load_bible_context에 모두 남아 있어야 한다."""
        bible = bible_service.get_or_create_bible(db_session, child.id)
        names = ["핑핑", "햇살이", "알록이", "삐용", "용동이", "달래"]

        for name in names:
            db_session.add(
                Character(
                    story_bible_id=bible.id,
                    name=name,
                    kind="object",
                    canonical_desc={"immutable": {}, "mutable": {}},
                    status="active",
                    origin=bible_service.ORIGIN_LEGACY,
                )
            )
        db_session.commit()

        context = bible_service.load_bible_context(db_session, child.id)
        cast_names = [char["name"] for char in context["characters"]]

        assert set(names).issubset(set(cast_names))

    def test_load_bible_context_includes_origin_key(self, db_session, child):
        """load_bible_context는 각 캐릭터 dict에 origin 키를 포함해야 한다."""
        bible = bible_service.get_or_create_bible(db_session, child.id)
        db_session.add(
            Character(
                story_bible_id=bible.id,
                name="핑핑",
                kind="object",
                canonical_desc={"immutable": {}, "mutable": {}},
                status="active",
                origin=bible_service.ORIGIN_LEGACY,
            )
        )
        db_session.commit()

        context = bible_service.load_bible_context(db_session, child.id)

        assert "origin" in context["characters"][0]
