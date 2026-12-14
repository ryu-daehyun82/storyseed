"""빠른 미리보기(kind=preview) — 참조 없이 텍스트만으로 그린다.

실측: 쪽당 12초(정식 2단 217초), 12쪽 2.4분(정식 45.8분). 대신 캐릭터가 쪽마다
다른 사람이 된다 — 12쪽에서 같은 인물로 보이는 쪽이 하나도 없었다.
이야기·장면·화풍을 먼저 확인하는 용도이고, 정식 생성은 kind=full 이다.
"""
import inspect

import pytest

from app.schemas.jobs import JobCreateRequest


class TestPreviewKind:
    def test_preview_is_an_allowed_kind(self):
        assert JobCreateRequest(kind="preview").kind == "preview"

    def test_default_is_full(self):
        assert JobCreateRequest().kind == "full"

    def test_unknown_kind_is_rejected(self):
        with pytest.raises(Exception):
            JobCreateRequest(kind="turbo")


class TestPreviewSkipsReferenceMachinery:
    """미리보기의 값어치는 참조를 안 쓰는 데서 나온다 — 시트도 2단도 건너뛴다."""

    def _src(self):
        from app.workers import handlers
        return inspect.getsource(handlers.illustration_handler)

    def test_sheets_are_not_generated(self):
        src = self._src()
        assert "needs_sheets = 0 if preview_only" in src, "미리보기에서 시트 예산이 잡힌다"
        assert "if preview_only or c.ref_image_s3_keys:" in src, "시트 생성 루프를 안 건너뛴다"

    def test_two_stage_is_disabled(self):
        assert 'illust_backend == "gpu2" and not preview_only' in self._src()

    def test_text_only_renderer_is_used(self):
        assert "render_page_text_only(" in self._src()


class TestTextOnlyRenderer:
    def test_declares_no_references(self):
        """참조를 안 쓴다는 사실이 결과에 남아야 한다 — 나중에 원인을 가릴 근거다."""
        from app.engines import illustration
        src = inspect.getsource(illustration.render_page_text_only)
        assert '"mode": "text_only"' in src
        assert '"used_refs": []' in src
        assert '"style_ref_keys": []' in src

    def test_spends_budget(self):
        """비용은 정식과 같은 방식으로 센다 — 미리보기도 이미지 한 장이다."""
        from app.engines import illustration
        assert "budget.spend(1)" in inspect.getsource(illustration.render_page_text_only)

    def test_reuses_the_scene_prompt(self):
        """화풍·장면은 정식과 같은 프롬프트를 써야 미리보기가 의미를 갖는다."""
        from app.engines import illustration
        assert "build_stage2_prompt(" in inspect.getsource(illustration.render_page_text_only)

    def test_routes_gpu_backends_to_text_to_image(self):
        from app.engines import illustration
        src = inspect.getsource(illustration.render_page_text_only)
        assert 'illust_backend in ("gpu", "gpu2")' in src
        assert "_gpu_generate(prompt, None" in src
