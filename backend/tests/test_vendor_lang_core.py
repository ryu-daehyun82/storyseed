"""vendor/lang-core 사본이 정본 커밋을 기록하고 있고 임포트된다."""
import os, re

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

def test_upstream_file_records_commit():
    p = os.path.join(_ROOT, "vendor", "lang-core", ".upstream")
    assert os.path.isfile(p)
    assert re.search(r"^commit=[0-9a-f]{40}$", open(p, encoding="utf-8").read(), re.M)

def test_lang_core_importable():
    import lang_core
    assert lang_core.ENGINE_VERSION.startswith("lang_core/")
