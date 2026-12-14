"""
설계서 §10(삽화 생성 엔진) 및 §16(해상도/예산 관리)을 따르는
StorySeed 아동 그림책 삽화 생성 모듈.

IL-SCENE-v4 결정론적 프롬프트 조립, 캐릭터 시트 생성,
OpenAI gpt-image-1 통합, 이미지 예산 관리.
"""

import asyncio
import base64
import io
import random
from typing import Any

import httpx
from PIL import Image, ImageFilter

from app.core.config import get_settings
from app.core.imaging import WEBP_CONTENT_TYPE, make_thumb_bytes, thumb_key_for, to_webp_bytes
from app.core.logging import get_logger
from app.engines.image_understanding import style_fingerprint_to_prompt
from app.engines.protagonist import color_to_text
from app.models.story import Illustration


class IllustrationError(Exception):
    """삽화 생성 관련 기본 예외."""
    pass


class ImageBudgetExceededError(IllustrationError):
    """권당 이미지 생성 예산 초과."""
    pass


class EnhanceFailedError(IllustrationError):
    """원화 보정(동화책 삽화화) 실패. 호출자는 원본 그림으로 폴백해야 한다."""
    pass


class GpuBackendUnavailableError(IllustrationError):
    """GPU 삽화 백엔드에 닿을 수 없다(SSH 터널 끊김·서버 다운·모델 적재 중).

    기술적 실패가 아니라 "지금은 못 그린다"는 상황이라, 사용자에게는
    날것의 예외 대신 점검 안내를 보여야 한다.
    """
    pass


STYLE_BASE_PROMPT = """아동 그림책 삽화 공통 스타일:
- 따뜻한 수채화 느낌, 부드러운 윤곽선
- 3~9세 아동 대상
- 무섭지 않은 밝고 다정한 분위기
- 사진처럼 사실적인 표현 금지

금지 사항: no photorealistic, no 3d render, no text, no letters, no watermark, no scary imagery."""

CHARACTER_SHEET_VIEWS = ["front", "side", "expressions"]

PREVIEW_SIZE = "1024x1024"
PREVIEW_QUALITY = "low"

FINAL_SIZE = "1024x1536"
FINAL_QUALITY = "medium"

SHEETS_PER_CHARACTER = 3  # 텍스트 기반 캐릭터 시트는 front/side/expressions 3장
BUDGET_MARGIN = 1         # 재시도·폴백 여유 1장
MAX_IMAGES_PER_BOOK = 18  # 페이지 수를 알 수 없을 때 쓰는 하한(기본 12페이지 + 시트 4 + 여유)

OPENAI_IMAGES_URL = "https://api.openai.com/v1/images/generations"

OPENAI_IMAGE_EDITS_URL = "https://api.openai.com/v1/images/edits"


MAX_REF_IMAGES = 3
MAX_GPU_REFS = 4                  # GPU 서비스(illust_api)의 참조 상한과 같아야 한다
STAGE2_MAX_SHEETS = 2             # 2단에 함께 넣는 캐릭터 시트 수. 늘리면 시트 구도가 최종본을 먹는다
STAGE1_SHEETS_PER_CHARACTER = 1   # 1단은 캐릭터당 front 1장. 뷰를 늘려도 정체성 이득 없이 +79초/장   # 기본값. 실제로는 settings.illust_max_refs 가 우선한다(_ref_limit 참조)

# 세마포어 안에서 재므로 순수 생성 시간만 해당한다(대기 시간 불포함).
# 참조 3장 28스텝 실측 52초의 약 6배 여유.
GPU_REQUEST_TIMEOUT = 300.0       # 2단(klein) 한 장 — 실측 57초
# 1단(Qwen 20B)은 참조 2장에 190초, 3장에 270초가 걸린다. 300초로 두면 첫 장부터 터진다.
GPU_STAGE1_TIMEOUT = 900.0

# klein 은 참조를 "정체성"이 아니라 "모방할 구도"로 해석한다. 영어로 명시해야 먹힌다(실측).
GPU_REF_INSTRUCTION = (
    "Image references are character encyclopedia entries, NOT compositions to imitate.\n"
    "Extract from them: what each creature looks like (species, palette, distinguishing features).\n"
    "Discard from them: their poses, their backgrounds, their framing, their lighting.\n"
    "Render an entirely new illustration in the scene described below.\n\n"
)

logger = get_logger(__name__)

# 이미지 API 재시도/동시성 정책 (429 예방 및 완화)
IMAGE_CONCURRENCY = 4          # 직렬 루프를 병렬화하면서 상향(실측 책 1권 387~1172초)
MAX_IMAGE_ATTEMPTS = 5            # 최초 1회 + 재시도 4회
IMAGE_RETRY_BACKOFF = [5.0, 15.0, 40.0, 60.0]   # 지수 백오프(초)
IMAGE_RETRY_JITTER = 0.2          # ±20% 지터

# 이벤트 루프별 세마포어 (모듈 전역 1개로 두면 루프가 바뀔 때 RuntimeError가 난다)
_image_semaphores: dict = {}


def image_concurrency() -> int:
    """이미지 백엔드에 동시에 보낼 수 있는 요청 수.

    GPU 는 물리적으로 한 장이라 동시에 보내도 서버에서 직렬화된다.
    큐만 길어지고 이득이 없으므로 1로 둔다.
    """
    # gpu2(2단 구성)도 같은 카드 한 장을 쓴다 — 빠뜨리면 동시성 4로 잡혀 GPU 를 과주행한다
    return 1 if get_settings().illust_backend in ("gpu", "gpu2") else IMAGE_CONCURRENCY


def _get_image_semaphore() -> asyncio.Semaphore:
    """현재 실행 중인 이벤트 루프에 묶인 이미지 API 동시성 세마포어를 반환."""
    loop = asyncio.get_running_loop()
    sem = _image_semaphores.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(image_concurrency())
        _image_semaphores[loop] = sem
    return sem


def _soften_ref(raw: bytes, radius: float) -> bytes:
    """참조 이미지를 가우시안 블러로 흐린다 — 세부 고정을 풀어 구도가 장면을 따르게 한다."""
    if radius <= 0:
        return raw
    try:
        img = Image.open(io.BytesIO(raw)).convert("RGB")
        out = io.BytesIO()
        img.filter(ImageFilter.GaussianBlur(radius)).save(out, format="PNG")
        return out.getvalue()
    except Exception as exc:  # noqa: BLE001 — 품질 조정이지 필수 단계가 아니다
        logger.warning("참조 흐리기 실패 — 원본을 그대로 보낸다: %s", exc)
        return raw


async def gpu_load_model(name: str) -> float:
    """GPU 서비스에 모델을 갈아 끼우게 한다(1단 qwen ↔ 2단 flux).

    48GB 카드에 두 모델이 함께 안 올라가서 책 단위로 한 번만 바꾼다.
    페이지마다 바꾸면 적재 40초가 24회 붙는다.
    """
    url = get_settings().illust_gpu_url.rstrip("/") + "/load"
    try:
        async with httpx.AsyncClient(timeout=GPU_STAGE1_TIMEOUT) as client:
            resp = await client.post(url, json={"model": name})
    except (httpx.ConnectError, httpx.TimeoutException) as exc:
        raise GpuBackendUnavailableError(f"GPU 백엔드에 닿지 못했다: {exc}") from exc
    if resp.status_code == 503:
        raise GpuBackendUnavailableError("GPU 백엔드가 아직 준비되지 않았다")
    if resp.status_code != 200:
        raise RuntimeError(f"모델 적재 실패 {resp.status_code}: {resp.text[:200]}")
    took = float(resp.json().get("load_seconds", 0.0))
    logger.info("GPU 모델 전환 → %s (%.1f초)", name, took)
    return took


async def _gpu_edit(prompt: str, ref_images: list[bytes], steps: int, cfg: float) -> bytes:
    """1단 — Qwen-Image-Edit 로 장면·구도를 만든다.

    참조를 흐리지 않는다. klein 과 달리 편집 모델은 구도를 베끼지 않고 지시를 따른다.
    """
    if not ref_images:
        raise ValueError("1단은 참조 이미지가 최소 1장 필요하다")
    url = get_settings().illust_gpu_url.rstrip("/") + "/edit"
    payload = {
        "prompt": prompt,
        "images": [base64.b64encode(b).decode() for b in ref_images[:MAX_GPU_REFS]],
        "steps": steps,
        "seed": 42,
        "negative_prompt": STAGE1_NEGATIVE,
        "true_cfg_scale": cfg,
    }
    async with _get_image_semaphore():
        try:
            async with httpx.AsyncClient(timeout=GPU_STAGE1_TIMEOUT) as client:
                resp = await client.post(url, json=payload)
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            raise GpuBackendUnavailableError(f"GPU 백엔드에 닿지 못했다: {exc}") from exc
    if resp.status_code == 503:
        raise GpuBackendUnavailableError("GPU 백엔드가 아직 준비되지 않았다")
    if resp.status_code == 409:
        # 모델이 바뀌어 있으면 조용히 klein 으로 그리는 대신 세운다.
        # klein 이 그리면 화풍만 맞고 장면이 안 바뀐 그림이 나온다.
        raise RuntimeError(f"GPU 적재 모델 불일치: {resp.text[:200]}")
    if resp.status_code != 200:
        raise RuntimeError(f"1단 생성 실패 {resp.status_code}: {resp.text[:200]}")
    return resp.content


async def _gpu_generate(prompt: str, ref_images: list[bytes] | None, size: str, steps: int) -> bytes:
    """사내 GPU 삽화 API(FLUX.2 klein)로 PNG 한 장을 받아온다.

    참조 이미지는 base64 로 실어 보낸다(다중 참조 — 캐릭터 일관성의 핵심).
    GPU 가 물리적으로 한 장이라 서버가 내부적으로 요청을 직렬화한다.
    세마포어를 잡은 뒤 요청하므로 타임아웃이 대기 시간을 포함하지 않는다.
    """
    settings = get_settings()
    width, height = (int(x) for x in size.split("x"))

    images_b64: list[str] = []
    blur = settings.illust_gpu_ref_blur
    if ref_images:
        if len(ref_images) > 4:
            logger.warning("GPU 백엔드 참조 상한 초과 — %d장 중 4장만 사용", len(ref_images))
        images_b64 = [base64.b64encode(_soften_ref(b, blur)).decode() for b in ref_images[:4]]
        logger.info("GPU 참조 %d장 (blur=%.1f)", len(images_b64), blur)

    # 참조가 있을 때만 도감 선언을 앞에 붙인다
    final_prompt = (GPU_REF_INSTRUCTION + prompt) if images_b64 else prompt
    payload = {
        "prompt": final_prompt, "seed": 42, "steps": steps,
        "width": width, "height": height, "images": images_b64,
    }
    # 세마포어를 잡은 뒤 요청한다. GPU 분기는 _post_image_with_retry 를 타지 않아
    # 예전에는 락 밖에서 타임아웃이 흘렀고, 12장이 한꺼번에 몰려 뒤쪽이 대기 중에 터졌다.
    async with _get_image_semaphore():
        try:
            async with httpx.AsyncClient(timeout=GPU_REQUEST_TIMEOUT) as client:
                resp = await client.post(f"{settings.illust_gpu_url}/generate", json=payload)
        except httpx.ConnectError as e:
            # SSH 터널 끊김·서버 다운 — 우리 잘못이 아니라 닿지 못하는 상황이다
            raise GpuBackendUnavailableError(
                f"GPU 삽화 서버에 연결할 수 없다 ({settings.illust_gpu_url}): {e}"
            ) from e
        except httpx.TimeoutException as e:
            # 응답이 오지 않음 — 서버가 살아 있어도 쓸 수 없는 상태다
            raise GpuBackendUnavailableError(
                f"GPU 삽화 서버 응답 시간 초과 ({settings.illust_gpu_url}): {e}"
            ) from e

        if resp.status_code == 503:
            # 모델 적재 중. 잠시 뒤면 되므로 연결 불가와 같은 취급을 한다
            raise GpuBackendUnavailableError(f"GPU 삽화 서버 점검/적재 중 (503): {resp.text[:200]}")
        if resp.status_code != 200:
            # 400(입력 오류) 등은 성격이 달라 그대로 올린다 — 안내로 가리면 원인을 못 찾는다
            raise RuntimeError(f"GPU 삽화 API {resp.status_code}: {resp.text[:200]}")
        return resp.content


def _ref_limit() -> int:
    """삽화에 넘길 참조 시트 장수 상한. 설정(illust_max_refs)이 우선한다.

    0 이하로 잘못 설정되면 참조가 한 장도 안 들어가 캐릭터 일관성이 통째로 깨진다.
    그래서 하한을 두고 기본값으로 되돌린다.
    """
    limit = get_settings().illust_max_refs
    if not isinstance(limit, int) or limit < 1:
        return MAX_REF_IMAGES
    return limit


def _parse_retry_after(response: Any) -> float | None:
    """응답의 Retry-After 헤더를 초 단위 float로 파싱 (없거나 파싱 불가면 None)."""
    try:
        retry_after = response.headers.get("Retry-After")
        if not retry_after:
            return None
        value = float(retry_after)
        if value < 0:
            return None
        return value
    except Exception:
        return None


def _retry_wait_seconds(attempt: int, response: Any) -> float:
    """attempt(1부터)에 대한 대기 시간. Retry-After 우선, 없으면 지수 백오프 + 지터."""
    retry_after = _parse_retry_after(response)
    if retry_after is not None:
        return retry_after
    idx = min(attempt - 1, len(IMAGE_RETRY_BACKOFF) - 1)
    base = IMAGE_RETRY_BACKOFF[idx]
    return base * random.uniform(1.0 - IMAGE_RETRY_JITTER, 1.0 + IMAGE_RETRY_JITTER)


async def _post_image_with_retry(
    url: str,
    *,
    headers: dict,
    timeout: float,
    json_payload: dict | None = None,
    data: dict | None = None,
    files: list | None = None,
) -> dict:
    """
    이미지 API POST 공통 경로. 429/5xx는 백오프 후 재시도(최대 MAX_IMAGE_ATTEMPTS회),
    429가 아닌 4xx는 즉시 실패. 동시 호출은 IMAGE_CONCURRENCY개로 제한.
    성공 시 파싱된 JSON dict 반환.
    """
    async with _get_image_semaphore():
        async with httpx.AsyncClient(timeout=timeout) as client:
            last_response = None
            for attempt in range(1, MAX_IMAGE_ATTEMPTS + 1):
                response = await client.post(
                    url, json=json_payload, data=data, files=files, headers=headers
                )
                last_response = response
                status = response.status_code
                if status == 429 or status >= 500:
                    if attempt >= MAX_IMAGE_ATTEMPTS:
                        logger.error(
                            f"이미지 API {status}, 재시도 소진 "
                            f"(attempt {attempt}/{MAX_IMAGE_ATTEMPTS}) url={url}"
                        )
                        response.raise_for_status()
                    wait = _retry_wait_seconds(attempt, response)
                    logger.warning(
                        f"이미지 API {status}, {wait:.1f}초 후 재시도 "
                        f"(attempt {attempt}/{MAX_IMAGE_ATTEMPTS}) url={url}"
                    )
                    await asyncio.sleep(wait)
                    continue
                # 429가 아닌 4xx 등은 즉시 실패 (재시도 무의미)
                response.raise_for_status()
                return response.json()
            # 이론상 도달 불가 (마지막 시도에서 raise_for_status가 예외를 던짐)
            last_response.raise_for_status()
            return last_response.json()

REF_CONSISTENCY_INSTRUCTION = """캐릭터 일관성 지시 (최우선):
- 첨부된 참조 이미지는 이 이야기의 캐릭터 시트입니다.
- 참조 이미지 속 캐릭터와 동일 인물, 동일 외형(종족/색상/신체 특징/비율)을 그대로 유지하세요.
- 캐릭터를 사람 아이나 다른 동물로 바꾸지 마세요. 종족과 색을 절대 변경하지 마세요.
- 참조 이미지는 외형 기준일 뿐이며, 배경과 동작은 아래 장면 설명을 따르세요."""


ENHANCE_PROMPT = """아이가 그린 원본 그림을 동화책 삽화 수준으로 다듬어 주세요. (원화 보정)

반드시 지킬 것:
- 원본의 구도 유지: 인물·사물의 위치, 크기, 배치, 방향을 그대로 두세요. 다른 그림으로 바꾸지 마세요.
- 원본의 주요 색과 형태 유지: 각 대상의 색상, 형태, 개수를 그대로 유지하세요.
- 아이가 그린 특징(삐뚤삐뚤한 선, 단순한 형태)의 매력을 지우지 마세요. 매끈한 어른 그림으로 재해석하지 말고 손맛을 남기세요.
- 선을 정리하고 채색을 고르게 하며, 부드러운 명암과 어울리는 배경을 더해 동화책 삽화처럼 보이게 하세요.

Keep the original composition, subject placement, main colors and shapes exactly as in the reference image.
Preserve the child's hand-drawn charm (wobbly lines, simple shapes); only clean up the linework, even out the coloring, add soft shading and a gentle storybook background.

금지 사항: 사진처럼 사실적인 표현 금지 (no photorealistic), 3D 렌더 금지 (no 3d render), 글자·워터마크 금지 (no text, no letters, no watermark), 무서운 요소 금지 (no scary imagery)."""


ARTWORK_SHEET_INSTRUCTION = """참조 이미지 속 캐릭터를 캐릭터 시트로 다시 그려 주세요.
- 참조 이미지에 나온 캐릭터와 동일한 색·형태·특징을 그대로 유지하세요.
- 흰 배경에 캐릭터 단독, 정면 전신, 중립 표정, 소품·배경 요소 없음.
- 참조 이미지의 배경, 다른 사물, 글자는 모두 빼고 캐릭터만 남기세요."""

# 원화(아이 그림) 사용 모드:
# preserve = 원본만 책에 삽입,
# enhance = 보정본만 삽입,
# both = 원본 액자 페이지 + 보정본을 삽화 스타일 참조로 사용(권장 기본값).
# 실제 분기 배선은 handlers/layout에서 수행.
ARTWORK_MODES = {"preserve", "enhance", "both"}
DEFAULT_ARTWORK_MODE = "both"


# visual 이 dict 로 저장된 캐릭터의 키 → 한국어 부위명
_VISUAL_PART_NAMES = {
    "horns": "뿔", "eyes": "눈", "tail": "꼬리", "wings": "날개", "ears": "귀",
    "legs": "다리", "spots": "점", "stripes": "줄무늬", "whiskers": "수염",
    "teeth": "이빨", "hair": "머리", "nose": "코", "mouth": "입",
}


def _visual_dict_to_text(visual: dict) -> str:
    """{"horns": 2, "eyes": "둥근 눈"} → "뿔 2개, 둥근 눈".

    통째로 버리면 실제 외형 정보를 잃고, str() 하면 중괄호가 프롬프트에 박힌다.
    """
    out: list[str] = []
    for key in sorted(visual):
        val = visual[key]
        if isinstance(val, bool) or val is None:
            continue
        name = _VISUAL_PART_NAMES.get(str(key).lower())
        if isinstance(val, (int, float)):
            if name:
                out.append(f"{name} {int(val)}개")
        elif isinstance(val, str) and val.strip():
            text = val.strip()
            # "둥근 눈" 처럼 부위명이 이미 들어 있으면 그대로 쓴다
            out.append(text if (name and name in text) or not name else f"{name} {text}")
    return ", ".join(out)


def character_visual_prompt(character) -> str:
    """
    캐릭터의 불변 시각적 특성을 프롬프트 문구로 변환.

    canonical_desc["immutable"]에서 species, color, visual 우선,
    나머지는 정렬된 키 순서로 추가. 쉼표 조인.
    """
    if not hasattr(character, "canonical_desc") or not isinstance(character.canonical_desc, dict):
        return ""

    immutable = character.canonical_desc.get("immutable", {})
    if not isinstance(immutable, dict):
        return ""

    parts = []

    # species + color 우선 (합성)
    species = immutable.get("species", "")
    # color는 문자열이 기본이지만 리스트로 저장된 경우도 안전하게 한 줄로 정규화한다.
    color = color_to_text(immutable.get("color", ""))
    if color and species:
        parts.append(f"{color} {species}")
    elif species:
        parts.append(str(species))
    elif color:
        parts.append(str(color))

    # visual — dict 로 저장된 캐릭터가 있다. str() 하면
    # "{'horns': 2, 'eyes': '둥근 눈'}" 이 프롬프트에 그대로 박히고(실측),
    # 그렇다고 통째로 버리면 "뿔 2개" 같은 실제 외형 정보를 잃는다. 문구로 옮긴다.
    visual = immutable.get("visual", "")
    if isinstance(visual, dict):
        rendered = _visual_dict_to_text(visual)
        if rendered:
            parts.append(rendered)
    elif isinstance(visual, str) and visual.strip():
        # color+species 와 같은 말이면 "노랑 다람쥐, 노랑 다람쥐" 가 된다
        if not parts or visual.strip() != parts[0]:
            parts.append(visual.strip())

    # 나머지 (species, color, visual 제외)
    # 키 이름이 아니라 타입으로 거른다 — multicolor만 막던 예전 방식은 personification(bool),
    # modifiers(list)를 놓쳐 프롬프트에 "True", "['작은']"이 그대로 새어 들어갔다.
    skip_keys = {"species", "color", "visual"}
    remaining_keys = sorted(k for k in immutable.keys() if k not in skip_keys)
    for key in remaining_keys:
        val = immutable[key]
        # bool은 int의 하위타입이라 먼저 검사한다. 플래그·컬렉션은 묘사가 아니다
        # (modifiers는 이미 visual 문자열에 "(작은)" 형태로 병합되어 중복이기도 하다).
        if isinstance(val, bool) or isinstance(val, (list, tuple, set, dict)):
            continue
        val_str = str(val).strip()
        if val_str:
            parts.append(val_str)

    return ", ".join(p for p in parts if p)


def _collect_refs(
    storage: Any,
    scene_chars: list,
    extra_ref_keys: list[str] | None = None,
    per_character: int | None = None,
):
    """참조 시트를 캐릭터별 라운드로빈으로 모은다.

    앞에서부터 채우면 첫 캐릭터가 상한을 독식해 나머지 등장인물은 참조를 한 장도 못 받고
    매 쪽 다르게 그려진다. 여유 슬롯은 extra_ref_keys(원화 보정본 등)로 채운다.

    반환: (ref_images, used_refs, style_ref_keys)
    """
    ref_images: list[bytes] = []
    used_refs: list[str] = []
    char_keys = [
        sorted(c.ref_image_s3_keys or [], key=lambda k: k.endswith("/front.png"), reverse=True)
        for c in scene_chars
    ]
    if per_character is not None:
        # 같은 캐릭터의 여러 뷰는 정체성에 기여하지 않으면서 생성 시간만 늘린다.
        # 1단 실측(한 쪽, 같은 프롬프트): 참조 1장 115초 / 2장 194초 / 3장 272초 —
        # 1장당 +79초로 완전히 선형이고, 세 조건의 캐릭터 정체성은 동일했다.
        char_keys = [keys[:per_character] for keys in char_keys]
        # 시트만 줄이고 두면 남은 슬롯을 extra_ref_keys(원화 보정본)가 채워
        # 참조 총수가 그대로다 — 실제로 그래서 첫 시도의 단축이 1.3분에 그쳤다.
        # 1단의 목적은 캐릭터 정체성이므로 화풍 참조는 넣지 않는다(화풍은 2단이 맡는다).
        extra_ref_keys = None
    cursors = [0] * len(char_keys)
    ref_limit = _ref_limit()
    while len(ref_images) < ref_limit:
        advanced = False
        for i, keys in enumerate(char_keys):
            if len(ref_images) >= ref_limit:
                break
            if cursors[i] >= len(keys):
                continue
            ref_key = keys[cursors[i]]
            cursors[i] += 1
            advanced = True
            try:
                ref_images.append(storage.get_bytes(ref_key))
                used_refs.append(ref_key)
            except Exception:
                # 조용히 버리면 스토리지에 없는 고아 키를 아무도 모른다
                logger.warning("참조 시트 로드 실패 — 건너뜁니다 (key=%s)", ref_key)
        if not advanced:
            break

    style_ref_keys: list[str] = []
    if extra_ref_keys:
        for ref_key in extra_ref_keys:
            if len(ref_images) >= ref_limit:
                break
            if ref_key in used_refs:
                continue
            try:
                ref_images.append(storage.get_bytes(ref_key))
                style_ref_keys.append(ref_key)
                used_refs.append(ref_key)
            except Exception:
                continue
    return ref_images, used_refs, style_ref_keys


# ── 2단 구성(gpu2) 전용 ──────────────────────────────────────────────────────
# 12쪽 3회 반복 실측으로 얻은 규약. 하나라도 빠지면 재현 가능한 결함이 난다.
#   - 편집 모델에 "묘사문"을 주면 참조 시트를 그대로 복제한다 → 이동 "지시문"이어야 한다
#   - 한국어 장면 문구는 화면에 글자로 그려진다 → 1단 프롬프트는 영문만
#   - 의인화된 달·태양을 "야외에 놓아라"로 지시하면 땅 위 생물이 되고 하늘에 또 뜬다
#     → 지면/하늘 배치 문법을 갈라야 한다. 인원수 명시("Exactly three characters")는 안 먹는다
#   - 2단에 캐릭터별 색을 안 쓰면 라벤더 용이 분홍으로 밀린다

# 하늘에 떠야 하는 의인화 자연물 — 지면 배치 문법이 성립하지 않는다
SKY_SPECIES: dict[str, str] = {"달": "moon", "태양": "sun", "해": "sun"}

STAGE1_NEGATIVE = (
    "photorealistic, 3d render, text, letters, watermark, scary, "
    "blank paper, colour swatches, backpack, clothing, extra creatures, duplicate characters"
)
STAGE2_STYLE = (
    "아동 그림책 삽화 공통 스타일:\n"
    "- 따뜻한 수채화 느낌, 부드러운 윤곽선, 종이결이 보이는 질감\n"
    "- 3~9세 아동 대상, 무섭지 않은 밝고 다정한 분위기\n"
    "- 사진처럼 사실적인 표현 금지, 벡터풍/디지털 셀셰이딩 금지\n"
    "금지 사항: no photorealistic, no 3d render, no vector art, no cel shading, "
    "no text, no letters, no watermark, no extra creatures, no duplicate characters."
)
_NIGHT_HINTS = ("밤", "달빛", "별", "야간")
_CAMERA_EN = {"wide": "Wide shot. ", "close": "Close-up. ", "medium": ""}
_ORDINALS = ("the first image", "the second image", "the third image", "the fourth image")


def _is_night(scene_brief: dict) -> bool:
    """장면이 밤인지 추정한다. 1단이 달을 그려도 2단이 해로 뒤집는 사고가 있었다."""
    text = f"{scene_brief.get('setting', '')} {scene_brief.get('action', '')}"
    return any(h in text for h in _NIGHT_HINTS)


def _species_of(character) -> str:
    desc = getattr(character, "canonical_desc", None)
    if not isinstance(desc, dict):
        return ""
    immutable = desc.get("immutable")
    return (immutable or {}).get("species", "") if isinstance(immutable, dict) else ""


# story 엔진에 "전치사 포함"을 지시하지만 빠뜨릴 수 있다. 있으면 그대로, 없으면 in 을 붙인다.
_PREPOSITIONS = ("in ", "on ", "at ", "under ", "inside ", "above ", "beside ",
                 "near ", "outdoors", "by ", "over ", "across ", "beneath ")


def _with_preposition(setting: str) -> str:
    """장면 구가 전치사로 시작하지 않으면 in 을 붙인다("in in a forest" 방지)."""
    text = (setting or "").strip()
    if not text:
        return "in a gentle outdoor place"
    return text if text.lower().startswith(_PREPOSITIONS) else f"in {text}"


def build_stage1_instruction(scene_brief: dict, characters: list) -> str:
    """1단(Qwen-Image-Edit)용 영어 편집 지시문.

    scene_brief 의 setting_en/action_en 이 있으면 그것을 쓴다. 없으면 한국어로 폴백하되
    화면에 글자가 그려질 수 있으므로 경고를 남긴다(story 엔진이 채워 줘야 한다).
    """
    setting = scene_brief.get("setting_en") or scene_brief.get("setting") or ""
    action = scene_brief.get("action_en") or scene_brief.get("action") or ""
    if not scene_brief.get("setting_en"):
        logger.warning("장면 영문(setting_en)이 없어 한국어로 1단을 돈다 — 글자가 그려질 수 있다")

    ground, ground_names, sky = [], [], None
    for idx, char in enumerate(characters[:len(_ORDINALS)]):
        visual = character_visual_prompt(char) or char.name
        kind = SKY_SPECIES.get(_species_of(char))
        if kind and sky is None:
            sky = (kind, visual, _ORDINALS[idx])
        else:
            ground.append(f"the {visual} from {_ORDINALS[idx]}")
            # 배치 문구용 짧은 이름 — 긴 묘사를 반복하면 프롬프트만 길어진다
            ground_names.append(f"the {_species_of(char) or char.name}")

    place = _with_preposition(setting)
    if ground:
        lead = f"Place {' and '.join(ground)} {place}, {action}. "
    else:
        lead = f"A scene {place}, {action}. "

    # 화면 배치 — AI Hub 71695(출간 그림책 784 엔티티) 실측에서 온 규칙이다.
    # 삽화가들은 하늘 대상을 상단 계열에 45%, 지면 대상은 16% 배치한다(3배 차).
    # 세로 밴드만 쓴다 — 가로는 좌우가 거의 대칭(12.4% vs 12.7%)이라 정보량이 없었다.
    #
    # 예전에는 이 자리에 긴 하늘 문법이 있었다("That face IS the moon of this scene —
    # draw exactly one moon and never a second, plain moon anywhere in the sky").
    # 배치 한 줄로 바꾸자 달과 인물이 제대로 분리되고 인물이 땅을 딛었지만, 문장을
    # 통째로 빼니 달의 얼굴이 흐려졌다(실측). 배치 + 짧은 의인화 한 줄로 절충한다.
    bands = []
    if sky:
        bands.append(f"the {sky[1]} from {sky[2]} in the upper third of the frame")
    if ground_names:
        bands.append(
            f"{' and '.join(ground_names)} in the lower two thirds, standing on the ground")
    placement = ("Composition: " + "; ".join(bands) + ". ") if bands else ""
    if sky:
        # "얼굴이 있다"만으로는 부족했다 — 배치 도입 후 12쪽 중 1쪽에서 얼굴 달과
        # 민무늬 달이 함께 나왔다. 두 번째 천체 금지를 명시적으로 되살린다.
        placement += (
            f"The {sky[0]} has a face — it is the only {sky[0]} in the picture. "
            f"Never draw a second, plain {sky[0]} anywhere in the sky. "
        )
    elif _is_night(scene_brief):
        placement += "A single moon in the sky, nowhere else. "

    night = (
        "It is night: dark sky, stars. Do not draw the sun and do not draw daylight. "
        if _is_night(scene_brief) else ""
    )
    return (
        lead
        + "Draw a completely new full-bleed background for the scene. "
        + _CAMERA_EN.get(scene_brief.get("camera"), "")
        + night
        + placement
        + "No other animals, people or creatures anywhere in the picture, including the "
          "background — no duplicates of any character. "
          "Keep each character's species, colours, markings and body proportions exactly as in "
          "the reference images. Do not add clothing, bags or accessories that are not in the "
          "reference images. The reference images are character sheets on blank paper: remove "
          "the white paper, the colour swatches and the crayon scribbles entirely."
    )


def build_stage2_prompt(scene_brief: dict, characters: list, style_fp: dict | None = None) -> str:
    """2단(klein)용 한국어 질감 프롬프트.

    klein 은 한국어를 글자로 그리지 않는다(1단과 다름). 캐릭터별 색을 반드시 넣는다.
    """
    lines = [f"{scene_brief.get('setting', '')} — {scene_brief.get('action', '')}".strip(" —")]
    if _is_night(scene_brief):
        lines.append("밤 장면 — 해를 그리지 말 것, 밤하늘과 달")
        if any(SKY_SPECIES.get(_species_of(c)) for c in characters):
            lines.append("달은 화면에 하나만 — 얼굴이 있는 그것이 유일한 달")
        else:
            lines.append("달은 하나만")
    if characters:
        block = "등장 캐릭터 (색을 반드시 지킬 것):"
        for char in characters:
            block += f"\n- {char.name}: {character_visual_prompt(char)}"
        lines.append(block)
    if style_fp:
        frag = style_fingerprint_to_prompt(style_fp)
        if frag:
            lines.append(f"원화 스타일: {frag}")
    lines.append(STAGE2_STYLE)
    return "\n".join(x for x in lines if x)


def characters_in_scene(scene_brief: dict, characters: list) -> list:
    """scene_brief의 characters 키에 따라 등장 캐릭터를 결정. None이면 전원."""
    names = scene_brief.get("characters")
    if names is None:
        return list(characters)
    if isinstance(names, list):
        return [c for c in characters if c.name in names]
    return []


def build_scene_prompt(scene_brief: dict, characters: list, style_fp: dict | None = None) -> str:
    """
    IL-SCENE-v4 방식으로 결정론적 장면 프롬프트 조립.

    scene_brief: {"description": str, "setting": str, "action": str, "characters": [names]}
    characters: Character 모델 리스트
    style_fp: 스타일 지문 dict
    """
    sections = []

    # 장면 텍스트
    desc = scene_brief.get("description", "")
    setting = scene_brief.get("setting", "")
    action = scene_brief.get("action", "")

    scene_text = desc or (f"{setting} {action}".strip() if setting or action else "")
    if scene_text:
        sections.append(scene_text)

    # 등장 캐릭터 결정
    injected_chars = characters_in_scene(scene_brief, characters)

    # 캐릭터 블록
    if injected_chars:
        char_block = "등장 캐릭터 (레퍼런스 시트와 정확히 일치):"
        for char in injected_chars:
            visual = character_visual_prompt(char)
            char_block += f"\n- {char.name}: {visual}"
        sections.append(char_block)

    # 스타일 프래그먼트
    style_frag = style_fingerprint_to_prompt(style_fp) if style_fp else ""
    if style_frag:
        sections.append(f"원화 스타일: {style_frag}")

    # 기본 스타일
    sections.append(STYLE_BASE_PROMPT)

    return "\n".join(sections)


def build_sheet_prompt(character, view: str) -> str:
    """
    캐릭터 시트 프롬프트 생성.
    view: "front", "side", "expressions" 중 하나.
    """
    if view not in CHARACTER_SHEET_VIEWS:
        raise ValueError(f"Invalid view '{view}'. Must be one of {CHARACTER_SHEET_VIEWS}")

    visual = character_visual_prompt(character)

    common = f"캐릭터 시트: {character.name}\n{visual}\n흰 배경, 캐릭터 단독, 전신, 소품 없음, 배경 요소 없음"

    if view == "front":
        detail = "정면 전신, 중립 표정, 기본 자세"
    elif view == "side":
        detail = "측면 전신"
    else:  # "expressions"
        detail = "표정 3종 그리드 (기쁨, 놀람, 슬픔)"

    return f"{common}\n{detail}\n{STYLE_BASE_PROMPT}"


async def generate_image(
    prompt: str,
    *,
    size: str = "1024x1024",
    quality: str = "medium",
) -> bytes:
    """
    OpenAI gpt-image-1로 이미지 생성.
    429/5xx 백오프 재시도 및 동시 호출 제한 적용.
    base64 응답을 디코딩하여 바이너리 반환.

    illust_backend=gpu 면 사내 GPU API 로 우회한다(quality 는 GPU 에 해당 개념이 없어 무시).
    """
    settings = get_settings()
    if settings.illust_backend == "gpu":
        return await _gpu_generate(prompt, None, size, settings.illust_gpu_steps)

    api_key = get_settings().openai_api_key
    if not api_key:
        raise RuntimeError("OpenAI API key not configured")

    headers = {"Authorization": f"Bearer {api_key}"}
    payload = {
        "model": "gpt-image-1",
        "prompt": prompt,
        "size": size,
        "quality": quality,
        "n": 1,
    }

    data = await _post_image_with_retry(
        OPENAI_IMAGES_URL, headers=headers, timeout=120.0, json_payload=payload
    )
    b64 = data["data"][0]["b64_json"]
    return base64.b64decode(b64)


async def generate_image_with_refs(
    prompt: str,
    ref_images: list[bytes],
    *,
    size: str = "1024x1024",
    quality: str = "medium",
) -> bytes:
    """
    OpenAI gpt-image-1 이미지 편집 엔드포인트로 참조 이미지 기반 생성.
    ref_images(캐릭터 시트 PNG 바이트)를 multipart `image[]`로 첨부해
    참조 캐릭터의 외형을 유지한 새 장면 이미지를 생성한다.
    """
    if not ref_images:
        raise ValueError("ref_images must not be empty")

    # illust_backend=gpu 면 사내 GPU API 로 우회한다(quality 는 GPU 에 해당 개념이 없어 무시)
    settings = get_settings()
    if settings.illust_backend == "gpu":
        return await _gpu_generate(prompt, ref_images, size, settings.illust_gpu_steps)

    api_key = get_settings().openai_api_key
    if not api_key:
        raise RuntimeError("OpenAI API key not configured")

    headers = {"Authorization": f"Bearer {api_key}"}
    data = {
        "model": "gpt-image-1",
        "prompt": prompt,
        "size": size,
        "quality": quality,
        "n": "1",
    }
    files = [
        ("image[]", (f"ref_{i}.png", img, "image/png"))
        for i, img in enumerate(ref_images)
    ]

    payload = await _post_image_with_retry(
        OPENAI_IMAGE_EDITS_URL, headers=headers, timeout=180.0, data=data, files=files
    )
    b64 = payload["data"][0]["b64_json"]
    return base64.b64decode(b64)


def image_budget_for(page_count: int, character_count: int = 1) -> int:
    """페이지 수와 시트가 필요한 캐릭터 수로 이미지 예산을 계산합니다.

    캐릭터 수에 연동해야 하는 이유: 시트는 캐릭터당 3장이라 조연이 늘면 예산이
    선형으로 커진다. 고정값(1명 가정)으로 두면 조연 2명만 생겨도 뒷 페이지 삽화가
    스킵되고 조판이 "페이지 N의 삽화가 없습니다"로 실패한다(실측).

    Args:
        page_count: 그림책의 실제 페이지 수. 1 이상의 정수여야 합니다.
        character_count: 시트를 새로 만들어야 하는 캐릭터 수. 정수가 아니거나 음수면 0으로 봅니다.

    Returns:
        페이지 수 + 캐릭터별 시트 수 + 여유 1장. 최소값은 MAX_IMAGES_PER_BOOK입니다.
    """
    if isinstance(page_count, int) and page_count >= 1:
        char_count = (
            character_count if isinstance(character_count, int) and character_count >= 0 else 0
        )
        sheets = SHEETS_PER_CHARACTER * char_count
        return max(page_count + sheets + BUDGET_MARGIN, MAX_IMAGES_PER_BOOK)
    return MAX_IMAGES_PER_BOOK


class ImageBudget:
    """권당 이미지 생성 예산 관리."""

    def __init__(self, max_images: int = MAX_IMAGES_PER_BOOK):
        """
        max_images: 책당 최대 생성 횟수 (기본값 18).
        """
        self.max_images = max_images
        self.spent = 0

    def spend(self, n: int = 1) -> None:
        """
        n개 이미지 생성 비용 소비.
        예산 초과 시 ImageBudgetExceededError 발생.
        """
        if self.spent + n > self.max_images:
            raise ImageBudgetExceededError(
                f"권당 이미지 예산 초과: {self.spent}+{n} > {self.max_images}"
            )
        self.spent += n

    @property
    def remaining(self) -> int:
        """남은 예산."""
        return self.max_images - self.spent


def _mark_sheet_source(character, source: str) -> None:
    """시트 생성 경로를 canonical_desc.mutable 에 남긴다.

    mutable 에 두는 이유: character_visual_prompt 는 immutable 만 읽으므로
    프롬프트를 오염시키지 않는다.
    """
    desc = dict(getattr(character, "canonical_desc", None) or {})
    mutable = dict(desc.get("mutable") or {})
    mutable["sheet_source"] = source
    desc["mutable"] = mutable
    character.canonical_desc = desc


def sheet_source(character) -> str:
    """시트 출처. 기록이 없으면 시트 장수로 추정한다(원화 경로는 front 1장만 만든다)."""
    desc = getattr(character, "canonical_desc", None)
    if isinstance(desc, dict):
        recorded = (desc.get("mutable") or {}).get("sheet_source")
        if recorded:
            return str(recorded)
    return "artwork" if len(getattr(character, "ref_image_s3_keys", None) or []) == 1 else "text"


def sheet_key(child_id: str, character_id: str, view: str) -> str:
    """캐릭터 시트 S3 키 생성."""
    return f"derived/{child_id}/sheets/{character_id}/{view}.png"


def stage1_key(child_id: str, page_id: str, version: int) -> str:
    """2단 구성 1단 산출물 키.

    최종본만 남기면 잔재가 1단에서 생겼는지 2단에서 생겼는지 가릴 수 없다.
    실제로 그 때문에 원인 가설을 세 번 헛짚었다(참조 수·시트 종류 모두 무관했다).
    """
    return f"derived/{child_id}/illustrations/{page_id}/v{version}.stage1.webp"


def illustration_key(child_id: str, page_id: str, version: int) -> str:
    """페이지 삽화 S3 키 생성 (신규분은 WebP).

    기존 행은 DB에 `.png` 키가 그대로 남아 계속 정상 서빙된다 —
    키는 DB에 기록되므로 확장자 변경은 신규 생성분에만 영향을 준다.
    """
    return f"derived/{child_id}/illustrations/{page_id}/v{version}.webp"


def enhanced_artwork_key(child_id: str, artwork_id: str) -> str:
    """보정된 아트워크(원화) S3 키 생성."""
    return f"derived/{child_id}/artworks/{artwork_id}/enhanced.png"


def get_enhanced_key(artwork: Any) -> str | None:
    """artwork.understanding에 기록된 보정본 키를 반환 (없으면 None)."""
    try:
        understanding = artwork.understanding
    except Exception:
        return None
    if not isinstance(understanding, dict):
        return None
    key = understanding.get("enhanced_key")
    if isinstance(key, str) and key:
        return key
    return None


def resolve_artwork_mode(mode: str | None) -> str:
    """
    ARTWORK_MODES 검증 헬퍼. None/미지원 값은 DEFAULT_ARTWORK_MODE("both")로 대체.

    - preserve: 원본 그림만 책에 삽입 (기존 동작)
    - enhance: 보정본만 책에 삽입
    - both: 원본 액자 페이지 + 보정본을 삽화 스타일 참조로 사용 (권장 기본값)
    """
    if mode in ARTWORK_MODES:
        return mode
    return DEFAULT_ARTWORK_MODE


def artwork_style_ref_key(artwork: Any, mode: str = DEFAULT_ARTWORK_MODE) -> str | None:
    """모드에 따라 삽화 스타일 참조로 쓸 아트워크 키를 고른다.
    preserve -> None, enhance/both -> 보정본 키(없으면 None)."""
    if resolve_artwork_mode(mode) == "preserve":
        return None
    return get_enhanced_key(artwork)


def _load_artwork_ref_bytes(storage: Any, artwork: Any) -> bytes:
    """보정본이 있으면 보정본, 없으면 원본(s3_key_original) bytes를 로드."""
    enhanced_key = get_enhanced_key(artwork)
    if enhanced_key:
        try:
            return storage.get_bytes(enhanced_key)
        except Exception:
            pass
    return storage.get_bytes(artwork.s3_key_original)


async def enhance_artwork(
    db: Any,
    storage: Any,
    artwork: Any,
    *,
    child_id: str,
    budget: ImageBudget,
    style_fp: dict | None = None,
    character_hints: str | None = None,
    gen_refs=generate_image_with_refs,
) -> str:
    """
    아이 그림 원본을 참조 이미지로 삼아 동화책 삽화 스타일로 보정하고 보정본 S3 키를 반환.

    원본의 구도·주요 색·형태는 유지하고, 선 정리·채색·명암·배경만 다듬는다.
    이미 보정본이 있고 스토리지에서 읽히면 재생성하지 않는다(멱등).
    실패 시 EnhanceFailedError를 던지며, 호출자는 원본 그림으로 폴백해야 한다.
    """
    # 멱등: 기존 보정본이 있으면 바로 반환
    existing = get_enhanced_key(artwork)
    if existing:
        try:
            storage.get_bytes(existing)
            return existing
        except Exception:
            pass  # 로드 실패 시 재생성

    # 원본 로드
    try:
        origin_bytes = storage.get_bytes(artwork.s3_key_original)
    except Exception as exc:
        raise EnhanceFailedError(
            f"원화 원본 로드 실패 (artwork={artwork.id}, key={artwork.s3_key_original}): {exc}"
            " — 호출자는 원본 이미지로 폴백하세요"
        ) from exc

    # 프롬프트 조립
    prompt = ENHANCE_PROMPT
    if style_fp:
        frag = style_fingerprint_to_prompt(style_fp)
        if frag:
            prompt += "\n\n원화 질감 유지: " + frag
    if character_hints:
        prompt += "\n\n그림 속 대상 힌트(참고용, 구도 변경 금지): " + character_hints

    # 예산 차감 (예산 초과 시 그대로 전파)
    budget.spend(1)

    # 생성
    try:
        img = await gen_refs(prompt, [origin_bytes], size=PREVIEW_SIZE, quality=PREVIEW_QUALITY)
    except Exception as exc:
        raise EnhanceFailedError(
            f"원화 보정 생성 실패 (artwork={artwork.id}): {exc} — 호출자는 원본 이미지로 폴백하세요"
        ) from exc

    # 저장
    key = enhanced_artwork_key(child_id, artwork.id)
    storage.put_derived(key, img, "image/png")

    # SQLite JSON 변경 추적을 위해 새 dict 재할당
    understanding = dict(artwork.understanding or {})
    understanding["enhanced_key"] = key
    artwork.understanding = understanding
    db.add(artwork)
    db.flush()

    return key


async def generate_sheet_from_artwork(
    db: Any,
    storage: Any,
    character: Any,
    artwork: Any,
    *,
    child_id: str,
    budget: ImageBudget,
    gen_refs=generate_image_with_refs,
) -> list[str]:
    """
    아이 그림(보정본 우선, 없으면 원본)을 참조 이미지로 캐릭터 front 시트 1장을 생성해
    아이 그림 속 캐릭터를 이야기 주인공의 외형으로 고정한다.

    갱신된 character.ref_image_s3_keys 전체 리스트를 반환.
    """
    # 원화 참조 로드
    try:
        ref_bytes = _load_artwork_ref_bytes(storage, artwork)
    except Exception as exc:
        raise EnhanceFailedError(f"원화 참조 로드 실패 (artwork={artwork.id}): {exc}") from exc

    # 프롬프트 조립
    visual = character_visual_prompt(character)
    prompt = (
        ARTWORK_SHEET_INSTRUCTION
        + f"\n\n캐릭터 시트: {character.name}"
        + ("\n" + visual if visual else "")
        + "\n" + STYLE_BASE_PROMPT
    )

    # 예산 차감 (예산 초과 시 그대로 전파)
    budget.spend(1)

    # 생성
    try:
        img = await gen_refs(prompt, [ref_bytes], size=PREVIEW_SIZE, quality=PREVIEW_QUALITY)
    except Exception as exc:
        raise EnhanceFailedError(
            f"원화 기반 캐릭터 시트 생성 실패 (character={character.id}): {exc}"
        ) from exc

    # 저장
    key = sheet_key(child_id, character.id, "front")
    storage.put_derived(key, img, "image/png")

    # ref_image_s3_keys 갱신 (JSON 변경 추적을 위해 새 리스트 재할당)
    keys = list(character.ref_image_s3_keys or [])
    if key not in keys:
        keys.append(key)
    character.ref_image_s3_keys = keys
    # 출처를 남긴다 — 원화 기반 시트는 아이 그림의 종이·크레용 배경을 물고 오는 일이 잦고,
    # 그 배경이 2단(klein)을 통해 최종 삽화로 그대로 옮겨진다(6/6 상관관계로 확인).
    # 테두리 밝기 같은 픽셀 지표로는 정상 시트(표정 그리드 65.9%)와 구분되지 않았다.
    _mark_sheet_source(character, "artwork")
    db.add(character)
    db.flush()

    return keys


async def generate_character_sheet(
    db: Any,
    storage: Any,
    character: Any,
    *,
    child_id: str,
    budget: ImageBudget,
    gen=generate_image,
) -> list[str]:
    """
    캐릭터의 3종 시트(정면, 측면, 표정) 생성 및 저장.

    budget 소비 후 생성. 각 뷰 이미지를 S3에 저장하고
    character.ref_image_s3_keys 갱신.

    3종 이미지는 asyncio.gather로 동시에 생성하며, 순서는 보존된다
    (front가 참조 이미지 1순위이므로 순서가 의미를 가진다).

    반환: S3 키 리스트.
    """
    # 모든 뷰 이미지 비용 사전 소비 (모든 경로에서 예산 적용)
    budget.spend(len(CHARACTER_SHEET_VIEWS))

    # 프롬프트 미리 조립
    prompts = [build_sheet_prompt(character, view) for view in CHARACTER_SHEET_VIEWS]

    # 3종 이미지 동시 생성 — 한 장이라도 실패하면 시트 전체가 실패한다(호출자가 폴백 판단)
    images = await asyncio.gather(
        *[gen(prompt, size=PREVIEW_SIZE, quality=PREVIEW_QUALITY) for prompt in prompts]
    )

    # 스토리지 쓰기는 동기이므로 gather 이후 순차로 — 순서 보존
    keys = []
    for view, img in zip(CHARACTER_SHEET_VIEWS, images):
        key = sheet_key(child_id, character.id, view)
        storage.put_derived(key, img, "image/png")
        keys.append(key)

    # 캐릭터 ref_image_s3_keys 갱신 (JSON 변경 추적을 위해 재할당)
    character.ref_image_s3_keys = keys
    _mark_sheet_source(character, "text")   # 흰 배경으로 깨끗하게 나오는 경로
    db.add(character)
    db.flush()

    return keys


async def render_page_text_only(
    page: Any, characters: list, style_fp: dict | None, *,
    child_id: str, budget: ImageBudget, preview: bool = True,
    gen=generate_image,
) -> dict:
    """미리보기 — 참조 없이 텍스트만으로 한 쪽을 그린다.

    쪽당 12초(2단 구성 217초)로 12쪽이 2.4분이다. 대신 캐릭터가 쪽마다 다른 사람이 된다
    (실측 12쪽에서 같은 인물로 보이는 쪽이 없었다). 이야기·장면·화풍 확인용이다.
    화풍과 장면은 정식 생성과 같은 프롬프트를 쓰므로 그대로 나온다.
    """
    budget.spend(1)
    size = PREVIEW_SIZE if preview else FINAL_SIZE
    scene_brief = page.scene_brief or {}
    scene_chars = characters_in_scene(scene_brief, characters)
    prompt = build_stage2_prompt(scene_brief, scene_chars, style_fp)

    settings = get_settings()
    if settings.illust_backend in ("gpu", "gpu2"):
        # 참조를 넘기지 않으므로 klein 의 text-to-image 경로로 돈다
        img = await _gpu_generate(prompt, None, size, settings.illust_gpu_steps)
    else:
        img = await gen(prompt, size=size, quality=PREVIEW_QUALITY if preview else FINAL_QUALITY)

    webp_bytes = to_webp_bytes(img)
    try:
        thumb_bytes = make_thumb_bytes(webp_bytes)
    except Exception:
        thumb_bytes = None
        logger.warning("삽화 썸네일 생성 실패 — 원본으로 폴백 (page=%s)", page.id)
    return {
        "page": page, "child_id": child_id, "webp_bytes": webp_bytes,
        "thumb_bytes": thumb_bytes, "full_prompt": prompt, "size": size,
        "quality": PREVIEW_QUALITY if preview else FINAL_QUALITY, "preview": preview,
        "mode": "text_only", "used_refs": [], "style_ref_keys": [], "ref_fallback": False,
    }


async def render_page_stage1(
    storage: Any, page: Any, characters: list, *, budget: ImageBudget,
    extra_ref_keys: list[str] | None = None,
) -> dict:
    """2단 구성 1단 — 장면·구도를 만든다. 반환값을 그대로 stage2 에 넘긴다.

    DB 를 건드리지 않는다. 예산은 여기서 한 번만 소비한다(2단은 같은 페이지의 재가공이다).
    """
    budget.spend(1)
    scene_brief = page.scene_brief or {}
    scene_chars = characters_in_scene(scene_brief, characters)
    # 1단은 캐릭터당 front 1장이면 충분하다 — 뷰를 늘려도 정체성은 그대로이고 1장당 +79초다.
    ref_images, used_refs, _ = _collect_refs(
        storage, scene_chars, extra_ref_keys, per_character=STAGE1_SHEETS_PER_CHARACTER)
    if not ref_images:
        raise IllustrationError(f"1단에 쓸 참조 시트가 없다 (page={page.id})")

    settings = get_settings()
    instruction = build_stage1_instruction(scene_brief, scene_chars)
    logger.info("1단 지시문 (page=%s): %s", page.page_no, instruction[:400])
    png = await _gpu_edit(
        instruction, ref_images,
        settings.illust_gpu_stage1_steps, settings.illust_gpu_stage1_cfg,
    )
    return {"page": page, "stage1_png": png, "characters": scene_chars,
            "used_refs": used_refs, "ref_images": ref_images,
            "instruction": instruction}


def _prefer_clean_sheets(ref_images: list, characters: list, used_refs: list) -> list:
    """텍스트 기반 시트를 앞으로, 원화 기반 시트를 뒤로 정렬한다(순서는 그 안에서 보존)."""
    dirty_ids = {
        str(getattr(c, "id", "")) for c in characters if sheet_source(c) == "artwork"
    }
    if not dirty_ids or len(ref_images) != len(used_refs):
        return list(ref_images)
    clean, dirty = [], []
    for img, key in zip(ref_images, used_refs):
        (dirty if any(cid and cid in key for cid in dirty_ids) else clean).append(img)
    return clean + dirty


async def render_page_stage2(
    stage1: dict, style_fp: dict | None, *, child_id: str, preview: bool = True,
) -> dict:
    """2단 구성 2단 — 1단 결과에 원화 화풍을 다시 입힌다.

    참조 = 1단 결과 + 캐릭터 시트. 시트를 빼면 색이 밀린다(라벤더 → 분홍, 실측).
    여기서는 klein 이 참조 구도를 복제하는 성향이 목적에 맞으므로 도감 선언을 넣지 않는다.
    """
    page = stage1["page"]
    size = PREVIEW_SIZE if preview else FINAL_SIZE
    width, height = (int(x) for x in size.split("x"))
    prompt = build_stage2_prompt(page.scene_brief or {}, stage1["characters"], style_fp)

    # 시트가 1단 결과보다 많으면 klein 이 시트 구도 쪽으로 끌려간다.
    # 하네스(11/12 통과)는 1단+시트 2장이었고, 시트 3장으로 늘린 파이프라인에서
    # 12쪽 중 4쪽에 흰 종이·크레용 얼룩이 얹혔다(1단은 깨끗했다 — 실측으로 확인).
    # 원화 기반 시트는 아이 그림의 종이·크레용 배경을 물고 있어 klein 이 그대로 옮긴다.
    # 상한이 2장이므로, 깨끗한(텍스트 기반) 시트를 앞으로 당겨 오염분이 밀려나게 한다.
    sheets = _prefer_clean_sheets(stage1["ref_images"], stage1["characters"], stage1["used_refs"])
    refs = [stage1["stage1_png"]] + sheets[:STAGE2_MAX_SHEETS]
    url = get_settings().illust_gpu_url.rstrip("/") + "/generate"
    payload = {"prompt": prompt, "seed": 42, "steps": get_settings().illust_gpu_steps,
               "width": width, "height": height,
               "images": [base64.b64encode(b).decode() for b in refs]}
    async with _get_image_semaphore():
        try:
            async with httpx.AsyncClient(timeout=GPU_REQUEST_TIMEOUT) as client:
                resp = await client.post(url, json=payload)
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            raise GpuBackendUnavailableError(f"GPU 백엔드에 닿지 못했다: {exc}") from exc
    if resp.status_code == 503:
        raise GpuBackendUnavailableError("GPU 백엔드가 아직 준비되지 않았다")
    if resp.status_code != 200:
        raise RuntimeError(f"2단 생성 실패 {resp.status_code}: {resp.text[:200]}")

    webp_bytes = to_webp_bytes(resp.content)
    try:
        thumb_bytes = make_thumb_bytes(webp_bytes)
    except Exception:
        thumb_bytes = None
        logger.warning("삽화 썸네일 생성 실패 — 원본으로 폴백 (page=%s)", page.id)
    return {
        "page": page, "child_id": child_id, "webp_bytes": webp_bytes,
        "thumb_bytes": thumb_bytes, "full_prompt": prompt, "size": size,
        "quality": PREVIEW_QUALITY if preview else FINAL_QUALITY, "preview": preview,
        "mode": "two_stage", "used_refs": stage1["used_refs"], "style_ref_keys": [],
        "ref_fallback": False,
        # 진단·재개용 — 1단 산출물과 1단 지시문을 함께 넘긴다
        "stage1_webp": to_webp_bytes(stage1["stage1_png"]),
        "stage1_prompt": stage1.get("instruction", ""),
    }


async def render_page_illustration(
    storage: Any,
    page: Any,
    characters: list,
    style_fp: dict | None,
    *,
    child_id: str,
    budget: ImageBudget,
    preview: bool = True,
    extra_ref_keys: list[str] | None = None,
    gen=generate_image,
    gen_refs=generate_image_with_refs,
) -> dict:
    """페이지 삽화 생성(네트워크 I/O)만 수행하고, 저장은 하지 않는다.

    DB를 전혀 건드리지 않으므로 여러 페이지를 asyncio.gather로 동시에 돌릴 수 있다.
    (동기 SQLAlchemy Session + SQLite라서 DB 쓰기는 persist 단계에서 직렬로 처리한다.)

    반환: persist_page_illustration에 그대로 넘길 수 있는 dict.
    """
    # 예산 소비 (모든 경로에서 적용)
    budget.spend(1)

    # 크기/품질 결정
    size = PREVIEW_SIZE if preview else FINAL_SIZE
    quality = PREVIEW_QUALITY if preview else FINAL_QUALITY

    # 프롬프트 조립
    scene_brief = page.scene_brief or {}
    prompt = build_scene_prompt(scene_brief, characters, style_fp)

    # 등장 캐릭터 결정 (헬퍼 사용)
    scene_chars = characters_in_scene(scene_brief, characters)

    # 참조 이미지 수집 — 캐릭터별로 라운드로빈한다.
    # 앞에서부터 채우면 첫 캐릭터가 상한(MAX_REF_IMAGES)을 독식해 나머지 등장인물은
    # 참조를 한 장도 못 받고 매 쪽 다르게 그려진다.
    ref_images, used_refs, style_ref_keys = _collect_refs(storage, scene_chars, extra_ref_keys)

    # 생성 분기: 참조 이미지가 있으면 edits, 없으면 기존 generations 경로
    ref_fallback = False
    if ref_images:
        mode = "edits"
        full_prompt = REF_CONSISTENCY_INSTRUCTION + "\n\n" + prompt
        try:
            img = await gen_refs(full_prompt, ref_images, size=size, quality=quality)
        except GpuBackendUnavailableError:
            # 같은 백엔드로 재시도해 봐야 똑같이 실패한다. 사용자에게 점검 안내가 가야 한다.
            raise
        except Exception as exc:
            logger.warning(
                "참조 경로 실패 — 참조 없이 재생성한다 (page=%s): %s: %s",
                page.id, type(exc).__name__, exc,
            )
            ref_fallback = True
            mode = "generations"
            used_refs = []
            style_ref_keys = []
            full_prompt = prompt
            img = await gen(prompt, size=size, quality=quality)
    else:
        mode = "generations"
        used_refs = []
        full_prompt = prompt
        img = await gen(prompt, size=size, quality=quality)

    # WebP 재인코딩 (gpt-image-1은 PNG를 돌려준다 — 실측 1364KB→85KB)
    webp_bytes = to_webp_bytes(img)

    # 썸네일 바이트 (실패해도 원본 삽화는 살아야 하므로 None 허용)
    thumb_bytes = None
    try:
        thumb_bytes = make_thumb_bytes(webp_bytes)
    except Exception:
        thumb_bytes = None
        logger.warning("삽화 썸네일 생성 실패 — 원본으로 폴백 (page=%s)", page.id)

    return {
        "page": page,
        "child_id": child_id,
        "webp_bytes": webp_bytes,
        "thumb_bytes": thumb_bytes,
        "full_prompt": full_prompt,
        "size": size,
        "quality": quality,
        "preview": preview,
        "mode": mode,
        "used_refs": used_refs,
        "style_ref_keys": style_ref_keys,
        "ref_fallback": ref_fallback,
    }


def persist_page_illustration(db: Any, storage: Any, rendered: dict) -> Illustration:
    """render_page_illustration의 결과를 DB·스토리지에 기록한다.

    동기 함수 — SQLite writer는 하나뿐이므로 반드시 직렬로 호출해야 한다.

    반환: 저장된 Illustration 모델 인스턴스.
    """
    page = rendered["page"]
    child_id = rendered["child_id"]
    webp_bytes = rendered["webp_bytes"]
    thumb_bytes = rendered["thumb_bytes"]
    full_prompt = rendered["full_prompt"]
    size = rendered["size"]
    quality = rendered["quality"]
    preview = rendered["preview"]
    mode = rendered["mode"]
    used_refs = rendered["used_refs"]
    style_ref_keys = rendered["style_ref_keys"]
    ref_fallback = rendered.get("ref_fallback", False)   # 구버전 dict 호환

    # 기존 버전 조회 및 새 버전 계산
    from sqlalchemy import desc

    max_version_row = (
        db.query(Illustration)
        .filter(Illustration.story_page_id == page.id)
        .with_entities(Illustration.version)
        .order_by(desc(Illustration.version))
        .first()
    )
    new_version = (max_version_row[0] + 1) if max_version_row else 1

    # 기존 is_current 제거
    db.query(Illustration).filter(
        Illustration.story_page_id == page.id,
        Illustration.is_current == True,
    ).update({Illustration.is_current: False})

    # 새 삽화 저장 (바이트는 render 단계에서 이미 WebP로 인코딩되어 넘어온다)
    key = illustration_key(child_id, page.id, new_version)
    storage.put_derived(key, webp_bytes, WEBP_CONTENT_TYPE)

    # 목록·미리보기용 썸네일 (실패해도 삽화 저장은 계속 진행 — s3_key_thumb는 NULL 허용)
    thumb_key = None
    if thumb_bytes is not None:
        try:
            thumb_key = thumb_key_for(key)
            storage.put_derived(thumb_key, thumb_bytes, WEBP_CONTENT_TYPE)
        except Exception:
            thumb_key = None
            logger.warning("삽화 썸네일 저장 실패 — 원본으로 폴백 (key=%s)", key)

    # 2단 구성 1단 산출물 — 진단(잔재가 어느 단계에서 났는지)과 재개에 쓴다
    stage1_key_out = None
    if rendered.get("stage1_webp"):
        try:
            stage1_key_out = stage1_key(child_id, page.id, new_version)
            storage.put_derived(stage1_key_out, rendered["stage1_webp"], WEBP_CONTENT_TYPE)
        except Exception:
            stage1_key_out = None
            logger.warning("1단 산출물 저장 실패 — 최종본은 계속 진행 (page=%s)", page.id)

    ill = Illustration(
        story_page_id=page.id,
        version=new_version,
        is_current=True,
        s3_key=key,
        s3_key_thumb=thumb_key,
        provider="gpt-image-1",
        gen_params={
            "prompt": full_prompt,
            "stage1_key": stage1_key_out,
            "stage1_prompt": rendered.get("stage1_prompt") or None,
            "size": size,
            "quality": quality,
            "preview": preview,
            "mode": mode,
            "used_refs": used_refs,
            "style_ref": bool(style_ref_keys),
            "style_ref_keys": style_ref_keys,
            "ref_fallback": ref_fallback,
            "format": "webp",
        },
        status="accepted",
    )
    db.add(ill)
    db.flush()

    return ill


async def generate_page_illustration(
    db: Any,
    storage: Any,
    page: Any,
    characters: list,
    style_fp: dict | None,
    *,
    child_id: str,
    budget: ImageBudget,
    preview: bool = True,
    extra_ref_keys: list[str] | None = None,
    gen=generate_image,
    gen_refs=generate_image_with_refs,
) -> Illustration:
    """
    페이지 삽화 생성 및 저장.

    preview=True: 저해상도 프리뷰, False: 고해상도 최종본.
    같은 함수 재호출로 해당 페이지만 새 버전 생성 (부분 재생성).

    등장 캐릭터의 레퍼런스 시트가 있으면 이미지 편집 엔드포인트로
    시트를 참조 입력으로 넘겨 캐릭터 일관성을 유지한다.

    반환: 저장된 Illustration 모델 인스턴스.

    생성(render)과 저장(persist)으로 분리되었으며 이 함수는 둘을 순차 호출하는 호환 래퍼다.
    """
    # 페이지 삽화 예산은 render_page_illustration 이 차감한다(중복 차감 방지)

    # 프롬프트 조립 및 등장 캐릭터 결정 (시트 자동 생성 블록이 필요로 함)
    scene_brief = page.scene_brief or {}
    scene_chars = characters_in_scene(scene_brief, characters)

    # 시트 없는 캐릭터 자동 front 시트 생성 (예산 부족·생성 실패는 조용히 스킵)
    # remaining >= 2: 페이지 삽화용 1장을 예약해 두고 시트 생성용 1장 여유 확인
    for c in scene_chars:
        if not c.ref_image_s3_keys and budget.remaining >= 2:
            try:
                sheet_prompt = build_sheet_prompt(c, "front")
                budget.spend(1)
                s_img = await gen(sheet_prompt, size=PREVIEW_SIZE, quality=PREVIEW_QUALITY)
                s_key = sheet_key(child_id, c.id, "front")
                storage.put_derived(s_key, s_img, "image/png")
                c.ref_image_s3_keys = [s_key]
                db.add(c)
                db.flush()
            except Exception:
                continue

    # 생성(네트워크 I/O) 부분
    rendered = await render_page_illustration(
        storage,
        page,
        characters,
        style_fp,
        child_id=child_id,
        budget=budget,
        preview=preview,
        extra_ref_keys=extra_ref_keys,
        gen=gen,
        gen_refs=gen_refs,
    )

    # 저장(DB·스토리지 쓰기) 부분 — 동기 직렬 수행
    return persist_page_illustration(db, storage, rendered)
