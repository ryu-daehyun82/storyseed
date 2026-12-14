"""삽화 벤치마크 지표 단위 테스트.

지표를 만들 때는 반드시 알려진 정답으로 먼저 검증한다. 이 세션에서 지표를 세 번
잘못 잡았다 — 흰여백은 구름을, 색상 히스토그램은 동굴 벽을, 테두리 밝기는
표정 그리드를 오판했다. 시트상관만 라벨 실측 2건에서 분리에 성공해 채택됐다.
"""
import numpy as np
import pytest
from PIL import Image

from scripts.illustration_benchmark import (
    NIGHT_SKY_MIN,
    RESIDUE_CLEAR,
    RESIDUE_SUSPECT,
    band,
    is_night,
    luma,
    night_sky_ratio,
    scene_diversity,
    sheet_residue,
)


def _img(color, size=(128, 128)):
    return Image.new("RGB", size, color)


def _noise(seed, size=(128, 128)):
    rng = np.random.default_rng(seed)
    return Image.fromarray(rng.integers(0, 255, (*size, 3), dtype=np.uint8))


class TestSheetResidue:
    def test_identical_image_scores_high(self):
        """잔재는 시트의 복사다 — 같은 그림이면 최대값에 가깝다."""
        sheet = _noise(1)
        assert sheet_residue(sheet, [sheet]) > 0.99

    def test_unrelated_image_scores_low(self):
        assert abs(sheet_residue(_noise(1), [_noise(2)])) < 0.3

    def test_takes_the_worst_sheet(self):
        """여러 시트 중 하나라도 베꼈으면 잡아야 한다."""
        sheet = _noise(3)
        assert sheet_residue(sheet, [_noise(4), sheet, _noise(5)]) > 0.99

    def test_no_sheets_is_zero(self):
        """참조가 없으면 판정 대상이 아니다 — 0 으로 두고 측정에서 뺀다."""
        assert sheet_residue(_noise(6), []) == 0.0

    def test_flat_image_does_not_divide_by_zero(self):
        assert sheet_residue(_img("white"), [_img("white")]) == 0.0

    def test_survives_style_transfer(self):
        """2단이 화풍을 바꿔도 명암 배치는 남는다 — 색이 아니라 회색조를 본다."""
        sheet = _noise(7)
        tinted = Image.blend(sheet.convert("RGB"), _img("orange"), 0.35)
        assert sheet_residue(tinted, [sheet]) > 0.6


class TestBands:
    @pytest.mark.parametrize(
        "score,expected",
        [(0.95, "잔재"), (RESIDUE_CLEAR, "잔재"), (0.4, "의심"),
         (RESIDUE_SUSPECT, "의심"), (0.1, "정상"), (-0.3, "정상")],
    )
    def test_band_boundaries(self, score, expected):
        assert band(score) == expected

    def test_thresholds_are_ordered(self):
        assert RESIDUE_SUSPECT < RESIDUE_CLEAR


class TestSceneDiversity:
    def test_identical_pages_score_zero(self):
        page = _noise(8)
        assert scene_diversity([page, page, page]) == pytest.approx(0.0, abs=0.1)

    def test_different_pages_score_high(self):
        assert scene_diversity([_img("black"), _img("white"), _img("black")]) > 90

    def test_single_page_is_zero(self):
        assert scene_diversity([_noise(9)]) == 0.0


class TestNightDetection:
    @pytest.mark.parametrize(
        "brief",
        [{"setting": "밤하늘 아래"}, {"setting": "달빛 아래"},
         {"setting": "숲", "action": "별을 보는 모습"}, {"setting": "야간 숲길"}],
    )
    def test_night_scenes(self, brief):
        assert is_night(brief) is True

    @pytest.mark.parametrize("brief", [{"setting": "숲속"}, {"setting": "강가"}, {}])
    def test_day_scenes(self, brief):
        assert is_night(brief) is False

    def test_luma_orders_dark_and_bright(self):
        assert luma(_img("black")) < luma(_img("gray")) < luma(_img("white"))


class TestNightSkyRatio:
    """밤/낮은 전체 광도로 못 가른다 — 수채는 종이가 밝다.

    실측: 밤 광도 0.67~0.70 / 낮 0.70~0.82 로 완전히 겹쳤고, 그 지표를 쓴 탓에
    제대로 그려진 밤 장면 3쪽을 '낮으로 그려졌다'고 잘못 보고했다.
    상단 하늘의 '어둡고 푸른' 화소 비율은 밤 22.0~24.5% / 낮 0.0~6.9% 로 갈린다.
    """

    def test_dark_blue_sky_scores_high(self):
        assert night_sky_ratio(_img((30, 40, 90))) > NIGHT_SKY_MIN

    def test_bright_sky_scores_low(self):
        assert night_sky_ratio(_img((190, 220, 250))) < NIGHT_SKY_MIN

    def test_green_forest_is_not_night(self):
        assert night_sky_ratio(_img((90, 140, 70))) < NIGHT_SKY_MIN

    def test_only_the_top_band_matters(self):
        """캐릭터가 어두워도 하늘이 밝으면 낮이다 — 상단만 본다."""
        im = Image.new("RGB", (192, 192), (200, 225, 250))
        im.paste(Image.new("RGB", (192, 100), (20, 25, 60)), (0, 92))
        assert night_sky_ratio(im) < NIGHT_SKY_MIN

    def test_bright_night_paper_still_detected(self):
        """수채 밤은 전체가 밝다 — 그래도 하늘이 남색이면 밤이다."""
        im = Image.new("RGB", (192, 192), (245, 240, 230))
        im.paste(Image.new("RGB", (192, 64), (60, 70, 120)), (0, 0))
        assert night_sky_ratio(im) > NIGHT_SKY_MIN
