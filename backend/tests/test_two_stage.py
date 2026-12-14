"""2단 구성(gpu2) 프롬프트 규약 단위 테스트.

12쪽 3회 반복 실측으로 얻은 규약을 고정한다. 하나라도 풀리면 재현 가능한 결함이 난다.
"""
import pytest

from app.engines.illustration import (
    SKY_SPECIES,
    _with_preposition,
    build_stage1_instruction,
    build_stage2_prompt,
    character_visual_prompt,
)


class _Char:
    def __init__(self, name, species, color=""):
        self.name = name
        self.canonical_desc = {"immutable": {"species": species, "color": color}}
        self.ref_image_s3_keys = [f"{name}/front.png"]


DRAGON = _Char("핑핑", "공룡", "보라색")
SQUIRREL = _Char("초코", "다람쥐", "노랑")
MOON = _Char("달님", "달", "노란색")


class TestStage1Instruction:
    """1단은 영어 편집 지시문이어야 한다 — 한국어는 화면에 글자로 그려진다."""

    def test_ground_characters_are_placed(self):
        out = build_stage1_instruction(
            {"setting_en": "in a cave", "action_en": "exploring"}, [DRAGON, SQUIRREL]
        )
        assert out.startswith("Place ")
        assert "the first image" in out and "the second image" in out

    def test_sheet_residue_is_named_for_removal(self):
        """흐리기로는 안 지워진다 — 명시적으로 지우라고 해야 한다."""
        out = build_stage1_instruction({"setting_en": "in a forest"}, [DRAGON])
        assert "character sheets on blank paper" in out
        assert "remove" in out

    def test_duplicates_and_accessories_blocked(self):
        out = build_stage1_instruction({"setting_en": "in a forest"}, [DRAGON])
        assert "no duplicates of any character" in out
        assert "Do not add clothing, bags or accessories" in out


class TestSkyCharacterGrammar:
    """의인화된 달·태양은 지면 배치 문법이 성립하지 않는다(가장 값진 실측)."""

    def test_moon_goes_to_the_sky_not_the_ground(self):
        out = build_stage1_instruction(
            {"setting_en": "under a night sky", "action_en": "gazing up"},
            [DRAGON, SQUIRREL, MOON],
        )
        assert "upper third of the frame" in out
        # 달을 지면 배치 목록에 넣으면 땅 위 정체불명 생물이 된다
        ground = out.split("Draw a completely new")[0]
        assert "달님" not in ground and "moon" not in ground.lower()

    def test_ground_characters_are_placed_low(self):
        """AI Hub 71695 실측: 지면 대상은 상단 계열이 16%뿐이다."""
        out = build_stage1_instruction(
            {"setting_en": "under a night sky"}, [DRAGON, MOON])
        assert "lower two thirds, standing on the ground" in out

    def test_moon_keeps_its_face_and_uniqueness(self):
        """배치만 주고 의인화 문장을 통째로 빼면 달 얼굴이 흐려졌다(실측).

        긴 문법은 배치로 대체했지만 이 한 줄은 남긴다.
        """
        out = build_stage1_instruction({"setting_en": "under a night sky"}, [MOON])
        assert "has a face" in out
        assert "only moon in the picture" in out
        # 배치만 넣고 이 구절을 빼자 12쪽 중 1쪽에서 얼굴 달과 민무늬 달이 함께 나왔다
        assert "Never draw a second, plain moon" in out

    def test_night_without_sky_character_still_bounds_the_moon(self):
        """달님이 없는 밤 장면에서도 klein 이 달을 둘로 그린 적이 있다."""
        out = build_stage1_instruction({"setting": "달빛 아래"}, [DRAGON])
        assert "A single moon in the sky, nowhere else." in out

    def test_sun_is_handled_like_the_moon(self):
        assert SKY_SPECIES["태양"] == "sun"
        out = build_stage1_instruction({"setting_en": "in a field"}, [_Char("해님", "태양")])
        assert "The sun has a face" in out
        assert "only sun in the picture" in out
        assert "Never draw a second, plain sun" in out


class TestNightScenes:
    """1단이 달을 그려도 2단이 해로 뒤집은 사고가 있었다 — 양쪽에 박아야 한다."""

    @pytest.mark.parametrize("setting", ["밤하늘 아래", "달빛 아래", "집 마당의 별밤"])
    def test_stage1_forbids_the_sun(self, setting):
        out = build_stage1_instruction({"setting": setting}, [DRAGON])
        assert "Do not draw the sun" in out

    @pytest.mark.parametrize("setting", ["밤하늘 아래", "달빛 아래"])
    def test_stage2_forbids_the_sun(self, setting):
        out = build_stage2_prompt({"setting": setting}, [DRAGON])
        assert "해를 그리지 말 것" in out

    def test_daytime_scene_has_no_night_clause(self):
        out = build_stage1_instruction({"setting_en": "in a sunlit forest"}, [DRAGON])
        assert "Do not draw the sun" not in out


class TestStage2Prompt:
    """2단에 캐릭터 색을 안 쓰면 라벤더 용이 분홍으로 밀린다(2쪽 모두 재현)."""

    def test_character_colours_are_present(self):
        out = build_stage2_prompt({"setting": "동굴"}, [DRAGON, SQUIRREL])
        assert "핑핑" in out and "보라색" in out
        assert "초코" in out and "노랑" in out

    def test_watercolour_style_is_enforced(self):
        out = build_stage2_prompt({"setting": "동굴"}, [DRAGON])
        assert "수채화" in out
        assert "벡터풍" in out  # Qwen 이 벡터풍으로 수렴하는 것을 되돌리는 것이 2단의 목적

    def test_style_fingerprint_is_included(self):
        """style_fp 분기를 실제로 밟는다.

        이 분기를 안 밟은 탓에 없는 함수(style_fragment)를 부르는 오타가 테스트를
        통과했고, 실제 책 12쪽이 2단에서 전멸했다(55분 소모).
        """
        out = build_stage2_prompt(
            {"setting": "동굴"}, [DRAGON],
            {"line_weight": "보통", "texture": "크레용", "palette": ["빨강", "파랑"]},
        )
        assert "원화 스타일:" in out

    def test_style_fingerprint_none_is_safe(self):
        out = build_stage2_prompt({"setting": "동굴"}, [DRAGON], None)
        assert "원화 스타일:" not in out

    def test_moon_character_gets_uniqueness_clause(self):
        out = build_stage2_prompt({"setting": "밤하늘 아래"}, [SQUIRREL, MOON])
        assert "얼굴이 있는 그것이 유일한 달" in out


class TestPromptHygiene:
    """실물 실행에서 드러난 프롬프트 오염 — 단위 테스트가 못 잡았던 것들."""

    def test_setting_with_preposition_is_not_doubled(self):
        """story 엔진은 전치사를 포함해 준다. 또 붙이면 "in in a forest" 가 된다."""
        out = build_stage1_instruction(
            {"setting_en": "in a forest under the moonlight", "action_en": "resting"}, [DRAGON]
        )
        assert "in in" not in out
        assert "in a forest under the moonlight" in out

    def test_setting_without_preposition_gets_one(self):
        out = build_stage1_instruction({"setting_en": "a sunlit forest"}, [DRAGON])
        assert "in a sunlit forest" in out

    @pytest.mark.parametrize(
        "text,expected",
        [("in a cave", "in a cave"), ("a cave", "in a cave"),
         ("outdoors at night", "outdoors at night"), ("", "in a gentle outdoor place")],
    )
    def test_preposition_helper(self, text, expected):
        assert _with_preposition(text) == expected

    def test_dict_visual_never_reaches_the_prompt(self):
        """visual 이 dict 로 저장된 캐릭터가 있다 — str() 하면 그대로 박힌다(실측)."""
        class C:
            name = "핑핑"
            canonical_desc = {"immutable": {
                "species": "공룡", "color": "보라색",
                "visual": {"horns": 2, "eyes": "둥근 눈"}}}
        out = character_visual_prompt(C())
        assert "{" not in out and "horns" not in out

    def test_dict_visual_details_are_kept(self):
        """통째로 버리면 '뿔 2개' 같은 실제 외형을 잃는다 — 문구로 옮긴다."""
        class C:
            name = "핑핑"
            canonical_desc = {"immutable": {
                "species": "공룡", "color": "보라색",
                "visual": {"horns": 2, "eyes": "둥근 눈"}}}
        out = character_visual_prompt(C())
        assert "보라색 공룡" in out
        assert "뿔 2개" in out
        assert "둥근 눈" in out

    def test_unknown_visual_keys_are_dropped_not_printed(self):
        """모르는 부위명은 숫자만 남기느니 빼는 편이 낫다."""
        class C:
            name = "x"
            canonical_desc = {"immutable": {
                "species": "용", "visual": {"sparkliness": 7, "wings": 2}}}
        out = character_visual_prompt(C())
        assert "sparkliness" not in out and "7" not in out
        assert "날개 2개" in out

    def test_visual_duplicating_species_is_dropped(self):
        """color+species 와 visual 이 같으면 "노랑 다람쥐, 노랑 다람쥐" 가 된다."""
        class C:
            name = "초코"
            canonical_desc = {"immutable": {
                "species": "다람쥐", "color": "노랑", "visual": "노랑 다람쥐"}}
        assert character_visual_prompt(C()) == "노랑 다람쥐"


class TestStage1Observability:
    """1단 산출물을 남기지 않으면 실패 원인을 가릴 수 없다.

    실제로 12쪽 중 6쪽에 시트 잔재가 났는데, 1단·2단 중 어디서 생겼는지 몰라
    원인 가설을 세 번 헛짚었다(참조 수·시트 종류·중복 시트 모두 무관했다).
    """

    def test_stage1_key_is_distinct_from_final(self):
        from app.engines.illustration import illustration_key, stage1_key
        final = illustration_key("child", "page", 3)
        s1 = stage1_key("child", "page", 3)
        assert s1 != final
        assert s1.endswith(".stage1.webp")
        assert "page" in s1 and "child" in s1

    def test_persist_stores_stage1_and_prompts(self):
        """persist 가 1단 산출물을 저장하고 gen_params 에 두 프롬프트를 남긴다."""
        from app.engines.illustration import persist_page_illustration

        puts = {}

        class _Storage:
            def put_derived(self, key, data, ctype):
                puts[key] = data

        class _Page:
            id = "page-1"
            page_no = 1

        class _Q:
            def filter(self, *a, **k): return self
            def with_entities(self, *a): return self
            def order_by(self, *a): return self
            def first(self): return None
            def update(self, *a, **k): return 0

        class _DB:
            added = []
            def query(self, *a, **k): return _Q()
            def add(self, obj): self.added.append(obj)
            def flush(self): pass

        db = _DB()
        rendered = {
            "page": _Page(), "child_id": "child-1", "webp_bytes": b"final",
            "thumb_bytes": None, "full_prompt": "2단 프롬프트", "size": "1024x1024",
            "quality": "low", "preview": True, "mode": "two_stage",
            "used_refs": ["a/front.png"], "style_ref_keys": [],
            "stage1_webp": b"stage1", "stage1_prompt": "Place the ...",
        }
        ill = persist_page_illustration(db, _Storage(), rendered)
        assert any(k.endswith(".stage1.webp") for k in puts), puts.keys()
        assert ill.gen_params["stage1_key"].endswith(".stage1.webp")
        assert ill.gen_params["stage1_prompt"] == "Place the ..."
        assert ill.gen_params["prompt"] == "2단 프롬프트"

    def test_persist_without_stage1_is_unchanged(self):
        """기존 단일 단계 경로는 1단 키가 없어야 한다(회귀 방지)."""
        from app.engines.illustration import persist_page_illustration

        class _Storage:
            def put_derived(self, key, data, ctype): pass

        class _Page:
            id = "page-1"
            page_no = 1

        class _Q:
            def filter(self, *a, **k): return self
            def with_entities(self, *a): return self
            def order_by(self, *a): return self
            def first(self): return None
            def update(self, *a, **k): return 0

        class _DB:
            def query(self, *a, **k): return _Q()
            def add(self, obj): pass
            def flush(self): pass

        rendered = {
            "page": _Page(), "child_id": "c", "webp_bytes": b"x", "thumb_bytes": None,
            "full_prompt": "p", "size": "1024x1024", "quality": "low", "preview": True,
            "mode": "edits", "used_refs": [], "style_ref_keys": [],
        }
        ill = persist_page_illustration(_DB(), _Storage(), rendered)
        assert ill.gen_params["stage1_key"] is None
        assert ill.gen_params["stage1_prompt"] is None


class TestStage2SheetBalance:
    """2단에 넣는 시트 수 — 늘리면 klein 이 시트 구도 쪽으로 끌려간다.

    하네스(11/12 통과)는 1단 결과 + 시트 2장이었다. 파이프라인이 3장으로 늘리자
    12쪽 중 4쪽에 흰 종이·크레용 얼룩이 얹혔다. 1단 산출물은 그 4쪽 모두 깨끗했으므로
    2단이 범인임이 확정됐다(1단 산출물 보존으로 처음 가려낸 사실).
    """

    def test_sheet_cap_is_two(self):
        from app.engines.illustration import MAX_GPU_REFS, STAGE2_MAX_SHEETS
        assert STAGE2_MAX_SHEETS == 2
        # 1단 결과 1장 + 시트 2장 = 3장 ≤ GPU 서비스 상한
        assert 1 + STAGE2_MAX_SHEETS <= MAX_GPU_REFS


class TestGpu2Concurrency:
    """gpu2 도 카드 한 장을 쓴다 — 분기에서 빠뜨리면 동시성 4로 GPU 를 과주행한다."""

    @pytest.mark.parametrize("backend,expected", [("gpu", 1), ("gpu2", 1), ("openai", 4)])
    def test_concurrency_per_backend(self, backend, expected, monkeypatch):
        from app.core.config import get_settings
        from app.engines.illustration import image_concurrency
        monkeypatch.setattr(get_settings(), "illust_backend", backend, raising=False)
        assert image_concurrency() == expected


class TestSheetProvenance:
    """시트 출처 — 픽셀 지표로는 정상/오염이 안 갈린다(실측).

    테두리 청결도: 정상 65.9~94.6%, 오염 68.5~84.0% 로 구간이 완전히 겹쳤다.
    표정 3종 그리드는 테두리까지 캐릭터가 차 있어 오염보다 낮게 나온다.
    판별자는 픽셀이 아니라 **생성 경로**다 — 원화 기반은 아이 그림의 종이·크레용
    배경을 물고 오고, 그 배경이 2단(klein)을 통해 최종 삽화로 옮겨진다.
    """

    def _char(self, cid, source, n_sheets):
        class C:
            id = cid
            ref_image_s3_keys = [f"k/{cid}/v{i}.png" for i in range(n_sheets)]
            canonical_desc = {"immutable": {}, "mutable": ({"sheet_source": source} if source else {})}
        return C()

    def test_recorded_source_wins(self):
        from app.engines.illustration import sheet_source
        assert sheet_source(self._char("a", "artwork", 3)) == "artwork"
        assert sheet_source(self._char("b", "text", 1)) == "text"

    def test_falls_back_to_sheet_count(self):
        """기록 이전 데이터 — 원화 경로는 front 1장만 만든다."""
        from app.engines.illustration import sheet_source
        assert sheet_source(self._char("c", None, 1)) == "artwork"
        assert sheet_source(self._char("d", None, 3)) == "text"

    def test_dirty_sheets_are_pushed_back(self):
        from app.engines.illustration import _prefer_clean_sheets
        dirty = self._char("dirty", "artwork", 1)
        clean = self._char("clean", "text", 2)
        imgs = [b"d", b"c1", b"c2"]
        keys = ["k/dirty/v0.png", "k/clean/v0.png", "k/clean/v1.png"]
        assert _prefer_clean_sheets(imgs, [dirty, clean], keys) == [b"c1", b"c2", b"d"]

    def test_all_clean_keeps_order(self):
        from app.engines.illustration import _prefer_clean_sheets
        c = self._char("x", "text", 2)
        imgs = [b"1", b"2"]
        keys = ["k/x/v0.png", "k/x/v1.png"]
        assert _prefer_clean_sheets(imgs, [c], keys) == imgs

    def test_length_mismatch_is_safe(self):
        """used_refs 와 길이가 어긋나면 손대지 않는다(순서를 망가뜨리지 않는다)."""
        from app.engines.illustration import _prefer_clean_sheets
        c = self._char("y", "artwork", 1)
        imgs = [b"1", b"2"]
        assert _prefer_clean_sheets(imgs, [c], ["k/y/v0.png"]) == imgs


class TestSheetSourcePairing:
    """연관 원화가 없는 캐릭터에 아무 그림이나 붙이면 정체성이 바뀐다.

    실측: 시트를 비우고 재생성했더니 캐릭터 5명이 전부 같은 달 그림에서 시트를 받아
    보라 용 '핑핑' 이 노란 초승달이 됐다. 배경은 깨끗해졌지만 훨씬 나쁜 상태였다.
    """

    def test_fallback_is_limited_to_a_single_unlinked_character(self):
        """임의 원화 폴백은 시트 대상이 한 명일 때만 허용한다.

        여럿이면 누가 그 그림의 주인인지 알 수 없다. 무조건 폴백하면 서로 무관한
        캐릭터가 같은 시트를 받는다(실측: 5명이 전부 달·해가 됐다).
        아이 그림 한 장 + 주인공 한 명이라는 기본 경로는 그대로 살아 있어야 한다.
        """
        import inspect
        from app.workers import handlers
        src = inspect.getsource(handlers.illustration_handler)
        assert "artwork_by_id.get(c.source_artwork_id) or (" not in src, "무조건 폴백이 되살아났다"
        assert "unlinked_sheet_targets == 1" in src, "단독 조건이 사라졌다"
        assert "unlinked_sheet_targets = sum(" in src, "카운트 계산이 사라졌다"


class TestStage1RefBudget:
    """1단 참조 수는 곧 생성 시간이다 — 캐릭터당 1장이면 충분하다.

    한 쪽·같은 프롬프트 실측: 참조 1장 115초 / 2장 194초 / 3장 272초.
    1장당 +79초로 완전히 선형이고, 세 조건 모두 캐릭터 정체성(종족·색·형태)이 같았다.
    같은 캐릭터의 side·expressions 뷰는 시간만 먹고 정체성에 기여하지 않는다.
    """

    class _Storage:
        def get_bytes(self, key):
            return key.encode()

    def _char(self, cid, views=("side", "front", "expressions")):
        class C:
            id = cid
            ref_image_s3_keys = [f"k/{cid}/{v}.png" for v in views]
        return C()

    def test_one_sheet_per_character(self):
        from app.engines.illustration import _collect_refs
        for n_chars in (1, 2, 3):
            chars = [self._char(f"c{i}") for i in range(n_chars)]
            _, used, _ = _collect_refs(self._Storage(), chars, None, per_character=1)
            assert len(used) == n_chars, f"{n_chars}명인데 참조 {len(used)}장"

    def test_front_is_the_one_chosen(self):
        """front 가 정면 기준이다 — side 가 뽑히면 옆모습으로 고정된다."""
        from app.engines.illustration import _collect_refs
        _, used, _ = _collect_refs(self._Storage(), [self._char("c0")], None, per_character=1)
        assert used == ["k/c0/front.png"]

    def test_unlimited_still_fills_to_limit(self):
        """기존 경로(OpenAI 등)는 그대로 상한까지 채운다 — 회귀 방지."""
        from app.engines.illustration import _collect_refs
        _, used, _ = _collect_refs(self._Storage(), [self._char("c0")], None)
        assert len(used) == 3

    def test_character_without_sheets_is_skipped(self):
        from app.engines.illustration import _collect_refs
        chars = [self._char("c0"), self._char("c1", views=())]
        _, used, _ = _collect_refs(self._Storage(), chars, None, per_character=1)
        assert used == ["k/c0/front.png"]

    def test_artwork_refs_do_not_refill_the_freed_slots(self):
        """시트만 줄이면 남은 슬롯을 원화 보정본이 채워 총수가 그대로다.

        실제로 그 탓에 첫 시도의 단축이 19분 예상 대비 1.3분에 그쳤다.
        1단의 목적은 캐릭터 정체성이고 화풍은 2단이 맡으므로 원화는 넣지 않는다.
        """
        from app.engines.illustration import _collect_refs
        extras = ["art/enhanced.png", "art/enhanced2.png"]
        _, used, style = _collect_refs(
            self._Storage(), [self._char("c0")], extras, per_character=1)
        assert used == ["k/c0/front.png"]
        assert style == []

    def test_existing_path_still_uses_artwork_refs(self):
        """기존 경로(OpenAI 등)는 원화 보정본을 스타일 참조로 계속 쓴다 — 회귀 방지."""
        from app.engines.illustration import _collect_refs
        chars = [self._char("c0", views=("front",))]
        _, used, style = _collect_refs(
            self._Storage(), chars, ["art/enhanced.png"])
        assert "art/enhanced.png" in used
        assert style == ["art/enhanced.png"]


class TestStepBudget:
    """1단 스텝 — 시간은 스텝에 완전히 선형이다(스텝당 7.0초 실측).

    한 쪽·같은 프롬프트: 28스텝 192초 / 20스텝 140초 / 14스텝 98초 / 8스텝 57초.
    28·20·14 의 결과는 눈으로 구분되지 않았고 8 에서 무너진다(달이 흐려지고
    캐릭터 색 구분이 뭉갠다). 14 로 12쪽 책을 돌려 45.8분 → 28.1분, 잔재 0쪽,
    캐릭터 일관성 유지를 확인했다.
    """

    def test_stage1_default_is_reduced(self):
        from app.core.config import Settings
        assert Settings.model_fields["illust_gpu_stage1_steps"].default == 14

    def test_stage2_keeps_full_steps(self):
        """2단은 원화 화풍을 입히는 단계라 줄이지 않는다 — 쪽당 57초로 비중도 작다."""
        from app.core.config import Settings
        assert Settings.model_fields["illust_gpu_steps"].default == 28

    def test_stage1_is_not_below_the_collapse_point(self):
        """8스텝에서 화질이 무너졌다 — 기본값이 그 아래로 내려가면 안 된다."""
        from app.core.config import Settings
        assert Settings.model_fields["illust_gpu_stage1_steps"].default > 8
