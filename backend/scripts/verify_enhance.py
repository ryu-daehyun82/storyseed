#!/usr/bin/env python3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncio
import argparse
import json
import base64
import traceback
import io
import math
import random
from types import SimpleNamespace

from PIL import Image, ImageDraw
import httpx

from app.engines.illustration import enhance_artwork, ImageBudget, EnhanceFailedError
from app.core.config import get_settings


class MemStorage:
    """인메모리 Storage 대체 (MinIO 의존 없이 검증)."""

    def __init__(self):
        self.objects = {}

    def put_derived(self, key, data, content_type):
        self.objects[key] = data
        return key

    def get_bytes(self, key):
        return self.objects[key]


class MemDB:
    """인메모리 DB 세션 대체."""

    def add(self, obj):
        pass

    def flush(self):
        pass


def draw_child_artwork(size: int = 512) -> bytes:
    """아이가 그린 듯한 보라색 공룡, 딸기, 해, 풀을 그린다."""
    img = Image.new("RGB", (size, size), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)

    rng = random.Random(7)

    # 공룡 몸통 (보라색, 삐뚤삐뚤한 다각형)
    body_base = [
        (200, 250),
        (280, 200),
        (350, 180),
        (380, 200),
        (360, 280),
        (280, 320),
        (180, 300),
    ]
    body_vertices = []
    for x, y in body_base:
        jx = x + rng.randint(-6, 6)
        jy = y + rng.randint(-6, 6)
        body_vertices.append((jx, jy))

    purple = (140, 70, 200)
    dark_purple = (90, 40, 140)
    draw.polygon(body_vertices, fill=purple, outline=dark_purple, width=5)

    # 목과 머리
    head_x, head_y = 180, 120
    draw.line(
        [
            (220 + rng.randint(-3, 3), 180 + rng.randint(-3, 3)),
            (head_x + rng.randint(-3, 3), head_y + rng.randint(-3, 3)),
        ],
        fill=dark_purple,
        width=5,
    )
    draw.ellipse(
        [head_x - 30, head_y - 30, head_x + 30, head_y + 30],
        fill=purple,
        outline=dark_purple,
        width=5,
    )

    # 눈
    white = (255, 255, 255)
    black = (0, 0, 0)
    draw.ellipse([head_x - 18, head_y - 15, head_x - 8, head_y - 5], fill=white, outline=black, width=2)
    draw.ellipse([head_x - 16, head_y - 13, head_x - 10, head_y - 7], fill=black)
    draw.ellipse([head_x + 8, head_y - 15, head_x + 18, head_y - 5], fill=white, outline=black, width=2)
    draw.ellipse([head_x + 10, head_y - 13, head_x + 16, head_y - 7], fill=black)

    # 꼬리 (삼각형)
    tail_vertices = [
        (380 + rng.randint(-3, 3), 200 + rng.randint(-3, 3)),
        (450 + rng.randint(-4, 4), 150 + rng.randint(-4, 4)),
        (420 + rng.randint(-3, 3), 240 + rng.randint(-3, 3)),
    ]
    draw.polygon(tail_vertices, fill=purple, outline=dark_purple, width=5)

    # 다리 2개 (짧고 뭉툭하게)
    leg1_x, leg1_y = 260, 320
    leg2_x, leg2_y = 320, 320
    draw.ellipse([leg1_x - 15, leg1_y, leg1_x + 15, leg1_y + 50], fill=purple, outline=dark_purple, width=5)
    draw.ellipse([leg2_x - 15, leg2_y, leg2_x + 15, leg2_y + 50], fill=purple, outline=dark_purple, width=5)

    # 딸기 3개 (아래쪽)
    red = (220, 40, 50)
    green_leaf = (60, 150, 60)
    strawberry_positions = [(150, 380), (280, 400), (380, 390)]
    for sx, sy in strawberry_positions:
        draw.ellipse([sx - 20, sy - 15, sx + 20, sy + 25], fill=red, outline=dark_purple, width=3)
        draw.polygon(
            [(sx - 5, sy - 15), (sx + 5, sy - 15), (sx, sy - 30)],
            fill=green_leaf,
            outline=dark_purple,
            width=2,
        )
        for _ in range(3):
            seed_x = sx + rng.randint(-15, 15)
            seed_y = sy + rng.randint(-10, 10)
            draw.ellipse([seed_x - 2, seed_y - 2, seed_x + 2, seed_y + 2], fill=black)

    # 바닥 풀선 (삐뚤삐뚤한 초록 선)
    green = (60, 150, 60)
    grass_points = []
    for gx in range(0, size + 40, 40):
        gy = 450 + rng.randint(-8, 8)
        grass_points.append((gx, gy))
    draw.line(grass_points, fill=green, width=6)

    # 해 (노란 원 + 광선 8줄)
    yellow = (255, 220, 50)
    sun_x, sun_y = 80, 80
    draw.ellipse([sun_x - 30, sun_y - 30, sun_x + 30, sun_y + 30], fill=yellow, outline=dark_purple, width=3)
    for angle_deg in [0, 45, 90, 135, 180, 225, 270, 315]:
        rad = angle_deg * 3.14159 / 180.0
        cos_val = math.cos(rad)
        sin_val = math.sin(rad)
        ray_start_x = int(sun_x + 34 * cos_val)
        ray_start_y = int(sun_y + 34 * sin_val)
        ray_end_x = int(sun_x + 62 * cos_val)
        ray_end_y = int(sun_y + 62 * sin_val)
        draw.line(
            [(ray_start_x, ray_start_y), (ray_end_x, ray_end_y)],
            fill=yellow,
            width=4,
        )

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


async def vision_compare(original_png: bytes, enhanced_png: bytes, api_key: str) -> dict:
    """gpt-4o 비전으로 원본과 보정본을 함께 비교 판정한다."""
    original_b64 = base64.standard_b64encode(original_png).decode("utf-8")
    enhanced_b64 = base64.standard_b64encode(enhanced_png).decode("utf-8")

    prompt_text = (
        "첫 번째 이미지는 아이가 그린 원본, 두 번째는 AI가 동화책 삽화 스타일로 보정한 결과다. "
        "두 이미지를 비교해 판정하라. 반드시 다음 JSON 스키마로만 답하라:\n"
        '{"same_composition": boolean, "same_main_subject_color": boolean, '
        '"looks_like_storybook_illustration": boolean, "description": string}\n'
        "설명: same_composition = 주요 대상의 위치·배치·구도가 원본과 같은가, "
        "same_main_subject_color = 가장 큰 주인공(공룡)의 색이 원본과 같은 보라색 계열인가, "
        "looks_like_storybook_illustration = 두 번째 이미지가 동화책 삽화처럼 다듬어졌는가. "
        "description 은 한국어로 두 이미지의 차이를 2~3문장."
    )

    payload = {
        "model": "gpt-4o",
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt_text},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{original_b64}"},
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{enhanced_b64}"},
                    },
                ],
            }
        ],
    }

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=180) as client:
        try:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                json=payload,
                headers=headers,
            )
            resp.raise_for_status()
        except httpx.HTTPStatusError as e:
            print(f"[API Error] Status {e.response.status_code}: {e.response.text}")
            raise

        data = resp.json()
        content = data["choices"][0]["message"]["content"]

        try:
            return json.loads(content)
        except json.JSONDecodeError:
            return {"raw": content}


async def main():
    parser = argparse.ArgumentParser(description="StorySeed 원화 보정 엔진 실검증")
    parser.add_argument("--out", default="verify_enhance_out")
    parser.add_argument("--child-id", default="verify-child")
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    settings = get_settings()
    api_key = settings.openai_api_key
    if not api_key:
        print("[ERROR] openai_api_key가 설정되지 않았습니다.")
        sys.exit(1)

    print("=" * 60)
    print("원화 보정 엔진 검증 (Real API)")
    print("=" * 60)

    result = {
        "step1_original_size": 0,
        "step2_enhanced_size": 0,
        "step2_enhanced_key": None,
        "step2_budget_remaining": 0,
        "idempotent": None,
        "step3_vision_verdict": {},
        "validation": "PENDING",
    }

    try:
        # STEP 1: 아이 그림 생성
        print("\n[STEP 1] 아이 그림 생성 (Pillow)...")
        original_png = draw_child_artwork(size=512)
        original_path = out_dir / "original_child_drawing.png"
        original_path.write_bytes(original_png)
        print(f"  저장 완료: {original_path}")
        print(f"  크기: {len(original_png)} bytes")
        result["step1_original_size"] = len(original_png)

        # STEP 2: 원화 보정 실행 (실 API)
        print("\n[STEP 2] 원화 보정 실행 (실 API)...")
        storage = MemStorage()
        db = MemDB()

        artwork = SimpleNamespace(
            id="verify-artwork",
            s3_key_original="originals/verify-child/verify-artwork.png",
            understanding=None,
        )
        storage.objects[artwork.s3_key_original] = original_png

        budget = ImageBudget(5)

        try:
            enhanced_key = await enhance_artwork(
                db,
                storage,
                artwork,
                child_id=args.child_id,
                budget=budget,
                style_fp={
                    "line_weight": "thick",
                    "coloring_style": "crayon",
                    "fill_pattern": "full",
                    "palette": ["보라색", "빨간색", "초록색"],
                },
                character_hints="보라색 공룡 한 마리, 빨간 딸기 3개",
            )
        except EnhanceFailedError as exc:
            print(f"[FAIL] 원화 보정 실패: {exc}")
            result["validation"] = "FAIL"
            out_dir.joinpath("verify_enhance_result.json").write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            sys.exit(1)

        print(f"  반환된 키: {enhanced_key}")
        assert enhanced_key in storage.objects, "enhanced_key가 storage에 없음"
        assert artwork.understanding is not None, "artwork.understanding이 설정되지 않음"
        assert artwork.understanding.get("enhanced_key") == enhanced_key, "enhanced_key 불일치"
        print("  확인 완료: 반환된 키가 storage에 저장되고 understanding에 기록됨")
        print(f"  예산 남은량: {budget.remaining}")

        enhanced_png = storage.objects[enhanced_key]
        enhanced_path = out_dir / "enhanced.png"
        enhanced_path.write_bytes(enhanced_png)
        print(f"  저장 완료: {enhanced_path}")
        print(f"  크기: {len(enhanced_png)} bytes")

        result["step2_enhanced_size"] = len(enhanced_png)
        result["step2_enhanced_key"] = enhanced_key
        result["step2_budget_remaining"] = budget.remaining

        # 멱등성 확인
        print("\n  멱등성 확인 (2번째 호출)...")
        budget_before = budget.remaining
        enhanced_key_2 = await enhance_artwork(
            db,
            storage,
            artwork,
            child_id=args.child_id,
            budget=budget,
            style_fp={
                "line_weight": "thick",
                "coloring_style": "crayon",
                "fill_pattern": "full",
                "palette": ["보라색", "빨간색", "초록색"],
            },
            character_hints="보라색 공룡 한 마리, 빨간 딸기 3개",
        )
        same_key = enhanced_key_2 == enhanced_key
        no_spend = budget.remaining == budget_before
        result["idempotent"] = same_key and no_spend
        print(f"  멱등 확인 결과: 동일 키 반환={same_key}, 추가 API 호출 없음={no_spend}")

        # STEP 3: gpt-4o 비전 비교 판정
        print("\n[STEP 3] gpt-4o 비전 비교 판정...")
        verdict = await vision_compare(original_png, enhanced_png, api_key)
        print("\n판정 원문:")
        print(json.dumps(verdict, ensure_ascii=False, indent=2))
        result["step3_vision_verdict"] = verdict

        passed = (
            bool(verdict.get("same_composition"))
            and bool(verdict.get("same_main_subject_color"))
            and bool(verdict.get("looks_like_storybook_illustration"))
        )
        result["validation"] = "PASS" if passed else "FAIL"

        banner = "=" * 60
        print(banner)
        if passed:
            print("PASS: 원화 보정이 구도·주요 색을 유지하며 동화책 삽화처럼 보정되었습니다.")
        else:
            print("FAIL: 원화 보정 판정 실패 — 위 판정 원문 확인")
        print(banner)

    except Exception as e:
        print(f"[ERROR] {type(e).__name__}: {e}")
        traceback.print_exc()
        sys.exit(1)

    result_path = out_dir / "verify_enhance_result.json"
    with open(result_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"\n결과 JSON 저장: {result_path}")


if __name__ == "__main__":
    asyncio.run(main())
