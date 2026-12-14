"""삽화 품질 벤치마크 — 릴리스마다 같은 방식으로 재는 재현 가능한 측정.

왜 필요한가 — 삽화 품질 판정을 눈으로만 하면 틀린다. 실제로 눈으로 매긴 라벨 12개 중
3개가 확대 재판정에서 뒤집혔다(배경 없는 시트 재현을 '정상'으로, 온전한 장면을 '잔재'로).
지표가 사람보다 안정적인 영역이 있고, 그 부분은 기계에 맡겨야 한다.

지표는 라벨된 실행 2건으로 먼저 분리력을 검증하고 통과한 것만 남겼다.
  - 시트상관: 잔재 0.268~0.932 / 정상 -0.305~0.287 → 두 실행 모두 분리
  - 흰여백  : 한 실행에서만 분리, 다른 실행에서 겹침 → 채택하지 않음
    (밝은 장면의 구름·크림 배경을 잔재로 오판한다. 이미 두 번 속았다.)

경계가 얇고 실행마다 어긋나므로(0.287 vs 0.268) 이진 게이트로 쓰지 않는다.
점수를 남기고 구간으로 표시한 뒤, 릴리스 간 추세로 판단한다.
"""
from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.db import SessionLocal          # noqa: E402
from app.core.storage import get_storage      # noqa: E402
from app.models.creation import Project       # noqa: E402
from app.models.ops import GenerationJob      # noqa: E402
from app.models.story import Illustration, Story, StoryPage  # noqa: E402

# 시트상관 구간 — 라벨 실측 기준. 0.5 이상은 두 실행 모두 예외 없이 잔재였다.
# 알려진 한계 — 화면을 채우는 큰 실루엣 캐릭터(무지개·해·달)는 정당한 장면에서도
# 시트와 형태가 겹쳐 점수가 오른다(실측 무지개 장면 0.314·0.574 가 모두 정상이었다).
# 해당 캐릭터가 등장하는 쪽은 점수를 그대로 믿지 말고 눈으로 확인할 것.
LARGE_SILHOUETTE_SPECIES = ("무지개", "태양", "해", "달", "구름")
RESIDUE_CLEAR = 0.50
RESIDUE_SUSPECT = 0.30
NIGHT_HINTS = ("밤", "달빛", "별", "야간")
# 밤 판정은 전체 광도로 하면 안 된다 — 수채는 종이가 밝아 밤 0.67~0.70 / 낮 0.70~0.82 로
# 완전히 겹친다(실측). 상단 하늘의 '어둡고 푸른' 화소 비율은 밤 22.0~24.5% / 낮 0.0~6.9% 로 갈린다.
NIGHT_SKY_MIN = 15.0


def _gray(im: Image.Image, n: int = 64) -> np.ndarray:
    return np.asarray(im.convert("L").resize((n, n))).astype(float)


def _pearson(a: np.ndarray, b: np.ndarray) -> float:
    a = a.ravel() - a.mean()
    b = b.ravel() - b.mean()
    denom = np.linalg.norm(a) * np.linalg.norm(b)
    return float(a @ b / denom) if denom else 0.0


def sheet_residue(page: Image.Image, sheets: list[Image.Image]) -> float:
    """페이지가 캐릭터 시트 레이아웃을 얼마나 베꼈는지(-1~1).

    잔재는 시트의 '복사'다 — 흰 종이·크레용 얼룩이 배경 자리에 그대로 온다.
    색이 아니라 명암 배치를 보므로 화풍 변환(2단)을 거쳐도 남는다.
    """
    g = _gray(page)
    return max((_pearson(g, _gray(s)) for s in sheets), default=0.0)


def scene_diversity(pages: list[Image.Image]) -> float:
    """인접 쪽 화면 차이 평균(%). 구도가 뭉치면 낮아진다."""
    if len(pages) < 2:
        return 0.0
    arrs = [np.asarray(p.convert("RGB").resize((128, 128))).astype(float) for p in pages]
    diffs = [np.abs(a - b).mean() / 255 * 100 for a, b in zip(arrs, arrs[1:])]
    return float(np.mean(diffs))


def is_night(scene_brief: dict) -> bool:
    text = f"{scene_brief.get('setting', '')} {scene_brief.get('action', '')}"
    return any(h in text for h in NIGHT_HINTS)


def luma(im: Image.Image) -> float:
    """전체 광도. 참고용으로만 남긴다 — 밤/낮 판정에는 쓰지 않는다(겹친다)."""
    return float(np.asarray(im.convert("L").resize((128, 128))).mean() / 255)


def night_sky_ratio(im: Image.Image) -> float:
    """상단 1/3 에서 '어둡고 푸른' 화소 비율(%). 밤 장면이면 높다."""
    a = np.asarray(im.convert("RGB").resize((192, 192))).astype(float) / 255
    top = a[:64]
    r, b = top[..., 0], top[..., 2]
    return float(((b > r + 0.04) & (top.max(2) < 0.72)).mean() * 100)


def band(score: float) -> str:
    if score >= RESIDUE_CLEAR:
        return "잔재"
    if score >= RESIDUE_SUSPECT:
        return "의심"
    return "정상"


def measure(job_prefix: str | None = None) -> dict:
    db, storage = SessionLocal(), get_storage()
    q = db.query(GenerationJob).order_by(GenerationJob.created_at.desc())
    job = next((j for j in q.limit(40).all() if j.id.startswith(job_prefix)), None) if job_prefix \
        else q.first()
    if job is None:
        raise SystemExit(f"작업을 찾지 못했다: {job_prefix}")

    project = db.query(Project).filter_by(id=job.project_id).first()
    story = db.query(Story).filter_by(project_id=project.id).first()
    if story is None:
        raise SystemExit("이야기가 없다 — 삽화 단계까지 간 작업이어야 한다")

    rows, images = [], []
    for page in (db.query(StoryPage).filter_by(story_id=story.id)
                 .order_by(StoryPage.page_no).all()):
        ill = (db.query(Illustration)
               .filter_by(story_page_id=page.id, is_current=True).first())
        if ill is None:
            rows.append({"page": page.page_no, "missing": True})
            continue
        img = Image.open(io.BytesIO(storage.get_bytes(ill.s3_key)))
        images.append(img)
        sheets = []
        for key in (ill.gen_params or {}).get("used_refs") or []:
            try:
                sheets.append(Image.open(io.BytesIO(storage.get_bytes(key))))
            except Exception:
                pass   # 고아 키는 지표에서 빠질 뿐, 측정을 세우지 않는다
        brief = page.scene_brief or {}
        score = sheet_residue(img, sheets)
        night = is_night(brief)
        sky = night_sky_ratio(img)
        rows.append({
            "page": page.page_no,
            "setting": brief.get("setting"),
            "residue": round(score, 3),
            "band": band(score),
            "night": night,
            "luma": round(luma(img), 3),
            "night_sky": round(sky, 1),
            "night_ok": (sky >= NIGHT_SKY_MIN) if night else None,
            "mode": (ill.gen_params or {}).get("mode"),
            "sheets": len(sheets),
        })

    scored = [r for r in rows if "residue" in r]
    night_rows = [r for r in scored if r["night"]]
    return {
        "job": job.id,
        "status": job.status,
        "title": story.title,
        "pages": len(rows),
        "measured": len(scored),
        "residue_clear": sum(1 for r in scored if r["band"] == "잔재"),
        "residue_suspect": sum(1 for r in scored if r["band"] == "의심"),
        "residue_mean": round(float(np.mean([r["residue"] for r in scored])), 3) if scored else None,
        "diversity": round(scene_diversity(images), 1),
        "night_pages": len(night_rows),
        "night_fail": sum(1 for r in night_rows if r["night_ok"] is False),
        "rows": rows,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="삽화 품질 벤치마크")
    ap.add_argument("job", nargs="?", help="작업 ID 접두사(생략 시 최근 작업)")
    ap.add_argument("--json", action="store_true", help="JSON 으로 출력")
    args = ap.parse_args()

    result = measure(args.job)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return

    print(f"작업 {result['job'][:8]} [{result['status']}] {result['title']}")
    print(f"{'쪽':>3} {'장면':<14}{'시트상관':>9}{'판정':>6}{'밤':>4}{'밤하늘%':>9}")
    for r in result["rows"]:
        if r.get("missing"):
            print(f"{r['page']:>3} {'(삽화 없음)':<14}")
            continue
        night = "밤" if r["night"] else ""
        mark = "" if r["night_ok"] is not False else " ← 낮으로 그려짐"
        print(f"{r['page']:>3} {str(r['setting'])[:13]:<14}{r['residue']:>9.3f}"
              f"{r['band']:>6}{night:>4}{r['night_sky']:>8.1f}%{mark}")
    print(f"\n측정 {result['measured']}/{result['pages']}쪽")
    print(f"  시트 잔재  확실 {result['residue_clear']}쪽 / 의심 {result['residue_suspect']}쪽"
          f" (평균 {result['residue_mean']})")
    print(f"  배경 다양성 {result['diversity']}%  (인접 쪽 화면 차이 평균, 높을수록 다양)")
    print(f"  밤 장면 {result['night_pages']}쪽 중 {result['night_fail']}쪽이 낮으로 그려짐")


if __name__ == "__main__":
    main()
