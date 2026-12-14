"""
TTS 엔진 - 기본 낭독 (MVP: Emotion Voice 제외)
"""

import asyncio
import logging
import uuid
import httpx
from app.core.config import get_settings
from app.services.media import sha256_hex
from app.models.story import AudioTrack, StoryPage


class UnknownVoiceError(Exception):
    """미지 보이스 프리셋"""
    pass


logger = logging.getLogger(__name__)

# OpenAI TTS 동시 호출 상한. 삽화 엔진의 IMAGE_CONCURRENCY 와 같은 값으로 맞춘다.
TTS_CONCURRENCY = 4

# 이벤트 루프별 세마포어. 모듈 전역 하나로 두면 루프가 바뀔 때 RuntimeError 가 난다
# (삽화 엔진의 _image_semaphores 와 같은 이유·같은 방식).
_tts_semaphores: dict = {}


def _get_tts_semaphore() -> asyncio.Semaphore:
    """현재 실행 중인 이벤트 루프에 묶인 TTS 동시성 세마포어를 반환한다."""
    loop = asyncio.get_running_loop()
    sem = _tts_semaphores.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(TTS_CONCURRENCY)
        _tts_semaphores[loop] = sem
    return sem


VOICE_PRESETS = {
    "warm_female": {"model": "gpt-4o-mini-tts", "voice": "nova"},
    "warm_male": {"model": "gpt-4o-mini-tts", "voice": "onyx"},
    "bright_child": {"model": "gpt-4o-mini-tts", "voice": "shimmer"},
}

SPEED_BY_AGE = {
    (3, 5): 0.85,
    (6, 7): 0.95,
    (8, 9): 1.0,
}


def speed_for_age(age: int) -> float:
    """나이에 따른 재생 속도 결정"""
    if age < 3:
        return 0.85
    elif 3 <= age <= 5:
        return 0.85
    elif 6 <= age <= 7:
        return 0.95
    elif 8 <= age <= 9:
        return 1.0
    else:
        return 1.0


def text_cache_hash(text: str, voice_preset: str, speed: float) -> str:
    """텍스트, 보이스, 속도로 캐시 해시 생성"""
    cache_key = f"{text}|{voice_preset}|{speed}"
    return sha256_hex(cache_key.encode("utf-8"))


def audio_key(child_id: str, track_id: str) -> str:
    """스토리지 키 생성"""
    return f"derived/{child_id}/audio/{track_id}.mp3"


async def synthesize(text: str, voice_preset: str, speed: float) -> bytes:
    """OpenAI TTS API를 통해 음성 합성"""
    if voice_preset not in VOICE_PRESETS:
        raise UnknownVoiceError(voice_preset)

    api_key = get_settings().openai_api_key
    if not api_key:
        raise RuntimeError("OpenAI API key is not configured")

    preset = VOICE_PRESETS[voice_preset]

    async with httpx.AsyncClient() as client:
        response = await client.post(
            "https://api.openai.com/v1/audio/speech",
            json={
                "model": preset["model"],
                "voice": preset["voice"],
                "input": text,
                "response_format": "mp3",
                "speed": speed,
            },
            headers={
                "Authorization": f"Bearer {api_key}",
            },
        )
        response.raise_for_status()
        return response.content


def estimate_duration_ms(text: str, speed: float) -> int:
    """음성 길이 추정 (한국어 기준: 분당 300음절)

    주의: 실제 mp3 길이를 측정하지 않고 문자 수 기반 근사치만 제공합니다.
    """
    n = len("".join(text.split()))
    minutes = n / (300 * speed)
    return max(1, int(minutes * 60_000))


async def ensure_page_audio(
    db,
    storage,
    page: StoryPage,
    *,
    child_id: str,
    voice_preset: str,
    age: int,
    synth=synthesize,
) -> AudioTrack:
    """페이지 음성 트랙 확보 (캐시 활용, 없으면 생성)"""
    if voice_preset not in VOICE_PRESETS:
        raise UnknownVoiceError(voice_preset)

    speed = speed_for_age(age)
    h = text_cache_hash(page.text, voice_preset, speed)

    same_page_current = db.query(AudioTrack).filter(
        AudioTrack.story_page_id == page.id,
        AudioTrack.text_hash == h,
        AudioTrack.is_current == True,
    ).first()

    if same_page_current:
        return same_page_current

    existing = db.query(AudioTrack).filter(AudioTrack.text_hash == h).first()

    if existing:
        max_version = (
            db.query(AudioTrack)
            .filter(AudioTrack.story_page_id == page.id)
            .with_entities(AudioTrack.version)
            .order_by(AudioTrack.version.desc())
            .first()
        )
        new_version = (max_version[0] if max_version else 0) + 1

        db.query(AudioTrack).filter(
            AudioTrack.story_page_id == page.id,
            AudioTrack.is_current == True,
        ).update({AudioTrack.is_current: False})

        track_id = str(uuid.uuid4())
        new_track = AudioTrack(
            id=track_id,
            story_page_id=page.id,
            version=new_version,
            is_current=True,
            s3_key=existing.s3_key,
            provider="openai-tts",
            voice_id=voice_preset,
            emotion_profile=None,
            duration_ms=existing.duration_ms,
            text_hash=h,
        )
        db.add(new_track)
        db.flush()
        return new_track

    track_id = str(uuid.uuid4())
    audio_bytes = await synth(page.text, voice_preset, speed)

    key = audio_key(child_id, track_id)
    storage.put_derived(key, audio_bytes, "audio/mpeg")

    db.query(AudioTrack).filter(
        AudioTrack.story_page_id == page.id,
        AudioTrack.is_current == True,
    ).update({AudioTrack.is_current: False})

    max_version = (
        db.query(AudioTrack)
        .filter(AudioTrack.story_page_id == page.id)
        .with_entities(AudioTrack.version)
        .order_by(AudioTrack.version.desc())
        .first()
    )
    new_version = (max_version[0] if max_version else 0) + 1

    new_track = AudioTrack(
        id=track_id,
        story_page_id=page.id,
        version=new_version,
        is_current=True,
        s3_key=key,
        provider="openai-tts",
        voice_id=voice_preset,
        emotion_profile=None,
        duration_ms=estimate_duration_ms(page.text, speed),
        text_hash=h,
    )
    db.add(new_track)
    db.flush()
    return new_track


def _persist_page_audio(
    db,
    storage,
    rendered: dict,
    *,
    child_id: str,
    voice_preset: str,
) -> AudioTrack:
    """render 결과를 스토리지·DB 에 기록한다.

    동기 함수 — SQLite writer 는 하나뿐이라 반드시 직렬로 호출해야 한다.
    """
    page = rendered["page"]
    h = rendered["hash"]
    speed = rendered["speed"]
    audio_bytes = rendered["audio"]

    track_id = str(uuid.uuid4())
    key = audio_key(child_id, track_id)
    storage.put_derived(key, audio_bytes, "audio/mpeg")

    db.query(AudioTrack).filter(
        AudioTrack.story_page_id == page.id,
        AudioTrack.is_current == True,
    ).update({AudioTrack.is_current: False})

    max_version = (
        db.query(AudioTrack)
        .filter(AudioTrack.story_page_id == page.id)
        .with_entities(AudioTrack.version)
        .order_by(AudioTrack.version.desc())
        .first()
    )
    new_version = (max_version[0] if max_version else 0) + 1

    new_track = AudioTrack(
        id=track_id,
        story_page_id=page.id,
        version=new_version,
        is_current=True,
        s3_key=key,
        provider="openai-tts",
        voice_id=voice_preset,
        emotion_profile=None,
        duration_ms=estimate_duration_ms(page.text, speed),
        text_hash=h,
    )
    db.add(new_track)
    db.flush()
    return new_track


async def synthesize_story(
    db,
    storage,
    pages: list[StoryPage],
    *,
    child_id: str,
    voice_preset: str,
    age: int,
    synth=synthesize,
) -> list[AudioTrack]:
    """스토리의 모든 페이지 음성 합성.

    TTS 호출만 동시에 하고 DB 쓰기는 페이지 순서대로 직렬로 한다 —
    동기 SQLAlchemy Session 은 태스크 간 공유가 불가능하고 SQLite writer 도 하나뿐이다.
    동시 호출 수는 _get_tts_semaphore() 가 TTS_CONCURRENCY 로 제한한다.

    이전의 text_hash 캐시 재사용은 DB 조회가 필요해 병렬 경로에서 제외했다 —
    페이지마다 새로 합성한다.
    """
    if voice_preset not in VOICE_PRESETS:
        raise UnknownVoiceError(voice_preset)

    async def _render(page: StoryPage) -> dict:
        speed = speed_for_age(age)
        h = text_cache_hash(page.text, voice_preset, speed)
        async with _get_tts_semaphore():
            audio_bytes = await synth(page.text, voice_preset, speed)
        return {"page": page, "hash": h, "speed": speed, "audio": audio_bytes}

    rendered_results = await asyncio.gather(
        *[_render(page) for page in pages], return_exceptions=True
    )

    tracks = []
    for page, rendered in zip(pages, rendered_results):
        if isinstance(rendered, Exception):
            logger.error(
                "페이지 %s 음성 합성 실패 — 건너뜁니다: %s", page.page_no, rendered
            )
            continue
        tracks.append(
            _persist_page_audio(
                db, storage, rendered, child_id=child_id, voice_preset=voice_preset
            )
        )
    return tracks
