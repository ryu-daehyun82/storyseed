#!/usr/bin/env python3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncio
import argparse
import json
import base64
from types import SimpleNamespace

import httpx

from app.engines.illustration import (
    build_sheet_prompt,
    generate_image,
    generate_image_with_refs,
    REF_CONSISTENCY_INSTRUCTION,
    STYLE_BASE_PROMPT,
)
from app.core.config import get_settings


async def vision_check(image_bytes: bytes, api_key: str) -> dict:
    """
    GPT-4o 비전 API를 사용하여 이미지의 캐릭터 일관성을 검증합니다.
    """
    b64 = base64.b64encode(image_bytes).decode("utf-8")

    payload = {
        "model": "gpt-4o",
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": "이 그림을 보고 판단하세요. 이 그림에 보라색 공룡이 있습니까? 아니면 사람 아이입니까? 반드시 다음 JSON 스키마로만 답하세요: {\"is_purple_dinosaur\": boolean, \"is_human_child\": boolean, \"description\": string}. description 은 그림에 실제로 보이는 것을 한국어로 한두 문장 서술.",
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{b64}"},
                    },
                ],
            }
        ],
    }

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=120) as client:
        try:
            response = await client.post(
                "https://api.openai.com/v1/chat/completions",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as e:
            print(f"\n[ERROR] API 오류: HTTP {e.response.status_code}")
            print(f"응답 본문:\n{e.response.text}")
            raise

        data = response.json()
        content = data["choices"][0]["message"]["content"]

        try:
            return json.loads(content)
        except json.JSONDecodeError:
            return {"raw": content}


async def main():
    parser = argparse.ArgumentParser(
        description="StorySeed 캐릭터 일관성 검증 스크립트"
    )
    parser.add_argument("--out", default="verify_out", help="출력 디렉터리")
    parser.add_argument("--size", default="1024x1024", help="이미지 크기")
    parser.add_argument("--quality", default="low", help="이미지 품질")
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    settings = get_settings()
    api_key = settings.openai_api_key

    if not api_key:
        print("[ERROR] OpenAI API 키가 설정되지 않았습니다.")
        sys.exit(1)

    print("\n" + "=" * 60)
    print("StorySeed 캐릭터 일관성 검증 시작")
    print("=" * 60)

    # 캐릭터 정의
    char = SimpleNamespace(
        name="핑핑",
        canonical_desc={
            "immutable": {
                "species": "공룡",
                "color": "보라색",
                "visual": "머리에 뿔 2개, 크고 둥근 눈",
            },
            "mutable": {},
        },
    )

    print(f"\n캐릭터: {char.name}")
    print(f"   종: {char.canonical_desc['immutable']['species']}")
    print(f"   색: {char.canonical_desc['immutable']['color']}")
    print(f"   특징: {char.canonical_desc['immutable']['visual']}")

    result = {
        "character": char.name,
        "character_desc": char.canonical_desc["immutable"],
        "steps": {},
    }

    try:
        # STEP 1: 캐릭터 시트 생성
        print("\n" + "-" * 60)
        print("STEP 1: front 캐릭터 시트 생성")
        print("-" * 60)

        sheet_prompt = build_sheet_prompt(char, "front")
        print(f"\n프롬프트:\n{sheet_prompt[:200]}...")

        print(f"\n이미지 생성 중 (크기: {args.size}, 품질: {args.quality})...")
        sheet = await generate_image(
            sheet_prompt, size=args.size, quality=args.quality
        )

        sheet_path = out_dir / "sheet_front.png"
        sheet_path.write_bytes(sheet)
        print(f"[OK] 저장됨: {sheet_path}")
        print(f"   파일 크기: {len(sheet)} 바이트")

        result["steps"]["1_sheet"] = {
            "prompt": sheet_prompt,
            "file": str(sheet_path),
            "size_bytes": len(sheet),
        }

        # STEP 2: 참조 이미지를 사용한 장면 생성
        print("\n" + "-" * 60)
        print("STEP 2: 참조 이미지를 사용한 장면 생성")
        print("-" * 60)

        scene = "핑핑이가 딸기 언덕에서 딸기를 먹는 장면"
        print(f"\n장면: {scene}")

        scene_prompt = (
            REF_CONSISTENCY_INSTRUCTION
            + "\n\n"
            + scene
            + "\n\n"
            + STYLE_BASE_PROMPT
        )
        print(f"\n전체 프롬프트:\n{scene_prompt[:200]}...")

        print(f"\n장면 이미지 생성 중 (크기: {args.size}, 품질: {args.quality})...")
        scene_img = await generate_image_with_refs(
            scene_prompt, [sheet], size=args.size, quality=args.quality
        )

        scene_path = out_dir / "scene_with_refs.png"
        scene_path.write_bytes(scene_img)
        print(f"[OK] 저장됨: {scene_path}")
        print(f"   파일 크기: {len(scene_img)} 바이트")

        result["steps"]["2_scene"] = {
            "scene_description": scene,
            "prompt": scene_prompt,
            "file": str(scene_path),
            "size_bytes": len(scene_img),
        }

        # STEP 3: GPT-4o 비전 검증
        print("\n" + "-" * 60)
        print("STEP 3: GPT-4o 비전 검증")
        print("-" * 60)

        print("\n비전 API 호출 중...")
        vision_result = await vision_check(scene_img, api_key)

        print("\n비전 판정 결과:")
        print(json.dumps(vision_result, ensure_ascii=False, indent=2))

        result["steps"]["3_vision_check"] = vision_result

        # 검증 판정
        is_success = (
            vision_result.get("is_purple_dinosaur", False)
            and not vision_result.get("is_human_child", True)
        )

        if is_success:
            print("\n" + "=" * 60)
            print("PASS: 보라색 공룡이 정확하게 생성되었습니다.")
            print("=" * 60)
            result["validation"] = "PASS"
        else:
            print("\n" + "=" * 60)
            print("FAIL: 캐릭터 일관성 검증 실패")
            print("=" * 60)
            result["validation"] = "FAIL"

    except Exception as e:
        print(f"\n[ERROR] 오류 발생:\n{type(e).__name__}: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

    # 결과 JSON 저장
    result_path = out_dir / "verify_result.json"
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"\n결과 저장됨: {result_path}")


if __name__ == "__main__":
    asyncio.run(main())
