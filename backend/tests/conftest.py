"""테스트 전역 설정.

삽화 관련 설정이 .env 를 읽게 되면서(illust_max_refs 등) 로컬 환경에 따라
테스트 결과가 달라지는 결합이 생겼다. 여기서 기본값으로 고정해 떼어놓는다.
"""
import pytest

from app.core.config import get_settings


@pytest.fixture(autouse=True)
def _pin_illustration_settings(monkeypatch):
    """삽화 설정을 코드 기본값으로 고정한다 (.env 무시)."""
    get_settings.cache_clear()
    s = get_settings()
    monkeypatch.setattr(s, "illust_backend", "openai", raising=False)
    monkeypatch.setattr(s, "illust_max_refs", 3, raising=False)
    monkeypatch.setattr(s, "illust_gpu_ref_blur", 4.0, raising=False)
    monkeypatch.setattr(s, "illust_gpu_steps", 28, raising=False)
    yield
    get_settings.cache_clear()
