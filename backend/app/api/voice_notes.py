from fastapi import APIRouter, Depends, File, Form, UploadFile, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field
from typing import Literal
from app.core.db import get_db
from app.api.deps import get_current_user
from app.models import User, Child
from app.models.creation import Project, VoiceNote
from app.core.storage import get_storage, voice_original_key
from app.services.media import (
    MAX_AUDIO_BYTES, MAX_AUDIO_SECONDS, MAX_TEXT_BYTES, MAX_TEXT_CHARS,
    ALLOWED_AUDIO_EXTS, UNSUPPORTED_AUDIO_EXTS, ALLOWED_TEXT_EXTS,
    DURATION_ESTIMATE_TOLERANCE, estimate_audio_duration, decode_text_file,
    normalize_story_text
)
from app.schemas.media import VoiceNoteResponse

router = APIRouter(prefix="/api/v1/projects/{project_id}/voice-notes", tags=["voice-notes"])


# schemas/media.py 를 다른 에이전트가 만지지 않도록 여기서만 쓰는 응답 모델을 정의한다.
class VoiceNoteUploadResponse(VoiceNoteResponse):
    duration_estimated: bool = False  # 서버가 길이를 추정했는지(클라이언트 미전송 시 True)


class VoiceNoteTextFileResponse(VoiceNoteResponse):
    truncated: bool = False  # MAX_TEXT_CHARS 상한을 넘어 앞부분만 저장했는지


class VoiceNoteTextResponse(VoiceNoteResponse):
    truncated: bool = False  # 상한을 넘어 앞부분만 저장했는지


# 요청 본문 크기 방어용 하드 상한 — 이 값을 넘으면 422로 거절하고,
# MAX_TEXT_CHARS ~ 이 값 사이는 앞부분만 잘라 저장하며 truncated=true 로 알린다.
TEXT_REQUEST_HARD_MAX = MAX_TEXT_CHARS * 2


class TextStoryRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=TEXT_REQUEST_HARD_MAX)
    by: Literal["child", "parent"] = "child"


def _get_owned_project(project_id: str, user: User, db: Session) -> Project:
    """Verify project ownership and return project or raise 404."""
    project = db.query(Project).join(
        Child, Child.id == Project.child_id
    ).filter(
        Project.id == project_id,
        Project.deleted_at.is_(None),
        Child.user_id == user.id,
        Child.deleted_at.is_(None)
    ).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.post("/", status_code=201, response_model=VoiceNoteUploadResponse)
async def create_voice_note(
    project_id: str,
    file: UploadFile = File(...),
    duration_seconds: int | None = Form(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
) -> VoiceNoteUploadResponse:
    """소리 파일을 올려 VoiceNote 로 저장한다(길이 메타데이터 포함)."""
    project = _get_owned_project(project_id, user, db)

    # 확장자 추출
    ext = (file.filename or "audio.webm").rsplit(".", 1)[-1].lower() if "." in (file.filename or "") else "webm"

    # 확장자 우선 — 허용 목록이면 content-type 이 이상해도 통과(모바일이 엉뚱한 content-type 을 보낸다).
    # 확장자가 낯설 때만 content-type 에서 확장자 후보를 뽑아 본다.
    if ext not in ALLOWED_AUDIO_EXTS and ext not in UNSUPPORTED_AUDIO_EXTS:
        content_type = file.content_type or ""
        if content_type.startswith("audio/") or content_type.startswith("video/"):
            subtype = content_type.split("/", 1)[1].split(";")[0].strip()
            subtype = subtype.removeprefix("x-")  # "x-m4a" → "m4a"
            if subtype in ALLOWED_AUDIO_EXTS:
                ext = subtype
            elif subtype in UNSUPPORTED_AUDIO_EXTS:
                ext = subtype
            else:
                raise HTTPException(status_code=415, detail="이 소리 파일은 아직 못 읽어요")
        else:
            raise HTTPException(status_code=415, detail="이 소리 파일은 아직 못 읽어요")

    if ext in UNSUPPORTED_AUDIO_EXTS:
        # 전사(Whisper)가 지원하지 않는 형식이라 저장해도 이야기 만들기 단계에서 잡이 통째로 실패한다.
        # 파이프라인에 전사 실패 폴백이 없으므로 업로드 시점에 친절히 막는다.
        raise HTTPException(
            status_code=415,
            detail="이 소리 파일은 아직 못 읽어요 — mp3, m4a, wav, webm 으로 바꿔서 올려 주세요"
        )

    data = await file.read()

    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="Audio too large")

    if len(data) == 0:
        raise HTTPException(status_code=422, detail="빈 파일이에요")

    # 길이 처리 — 클라이언트가 보내면 그 값을, 없으면 서버가 근사한다
    duration_estimated = False
    if duration_seconds is not None:
        if duration_seconds <= 0:
            raise HTTPException(status_code=422, detail="Invalid duration")
        if duration_seconds > MAX_AUDIO_SECONDS:
            raise HTTPException(status_code=413, detail="너무 긴 소리예요 — 3분까지 올릴 수 있어요")
    else:
        duration_estimated = True
        est = estimate_audio_duration(data, ext)
        if est is None:
            # 추정 실패해도 진행 — 전사에는 영향이 없다
            duration_seconds = 0
        else:
            # 추정치는 오차가 커서 확실히 넘을 때만 막는다
            if est > MAX_AUDIO_SECONDS * DURATION_ESTIMATE_TOLERANCE:
                raise HTTPException(status_code=413, detail="너무 긴 소리예요 — 3분까지 올릴 수 있어요")
            duration_seconds = est

    note = VoiceNote(
        project_id=project.id,
        child_id=project.child_id,
        s3_key_original="",
        duration_seconds=duration_seconds
    )
    db.add(note)
    db.flush()

    storage = get_storage()
    key = voice_original_key(project.child_id, note.id, ext)
    storage.put_original(key, data, file.content_type or "application/octet-stream")

    note.s3_key_original = key
    db.commit()
    db.refresh(note)

    return VoiceNoteUploadResponse(
        id=note.id,
        project_id=note.project_id,
        duration_seconds=note.duration_seconds,
        transcript=note.transcript,
        duration_estimated=duration_estimated
    )


@router.post("/text", status_code=201, response_model=VoiceNoteTextResponse)
def create_text_story(
    project_id: str,
    body: TextStoryRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
) -> VoiceNoteTextResponse:
    """이야기를 텍스트로 직접 입력해 VoiceNote(transcript)로 저장한다."""
    project = _get_owned_project(project_id, user, db)

    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="Empty text")

    truncated = len(text) > MAX_TEXT_CHARS
    if truncated:
        # 아이 이야기를 통째로 버리지 않고 앞부분만 쓴다(의미 보존)
        text = text[:MAX_TEXT_CHARS]

    # by("child"|"parent")는 입력 주체 검증용 — 현재 저장 컬럼 없음
    note = VoiceNote(
        project_id=project.id,
        child_id=project.child_id,
        s3_key_original="",
        duration_seconds=0,
        transcript=text
    )
    db.add(note)
    db.commit()
    db.refresh(note)

    return VoiceNoteTextResponse(
        id=note.id,
        project_id=note.project_id,
        duration_seconds=note.duration_seconds,
        transcript=note.transcript,
        truncated=truncated
    )


@router.post("/text-file", status_code=201, response_model=VoiceNoteTextFileResponse)
async def create_text_story_from_file(
    project_id: str,
    file: UploadFile = File(...),
    by: Literal["child", "parent"] = Form("parent"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
) -> VoiceNoteTextFileResponse:
    """기기에 저장된 글 파일(.txt/.md)을 올려 VoiceNote(transcript)로 저장한다."""
    project = _get_owned_project(project_id, user, db)

    ext = (file.filename or "").rsplit(".", 1)[-1].lower() if "." in (file.filename or "") else ""
    if ext not in ALLOWED_TEXT_EXTS:
        raise HTTPException(status_code=415, detail="이 글 파일은 아직 못 읽어요")

    data = await file.read()

    if len(data) > MAX_TEXT_BYTES:
        raise HTTPException(status_code=413, detail="글 파일이 너무 커요")

    raw = decode_text_file(data)
    if raw is None:
        raise HTTPException(status_code=400, detail="글자를 읽을 수 없어요")

    text = normalize_story_text(raw)

    if len(text) < 1:
        raise HTTPException(status_code=422, detail="글이 비어 있어요")

    truncated = len(text) > MAX_TEXT_CHARS
    if truncated:
        # 아이 이야기를 통째로 버리지 않고 앞부분만 쓴다
        text = text[:MAX_TEXT_CHARS]

    # 원본 파일은 스토리지에 저장하지 않는다 — 본문이 DB(transcript)에 있으면 충분하다.
    # by("child"|"parent")는 입력 주체 검증용이며 현재 저장 컬럼이 없다.
    note = VoiceNote(
        project_id=project.id,
        child_id=project.child_id,
        s3_key_original="",
        duration_seconds=0,
        transcript=text
    )
    db.add(note)
    db.commit()
    db.refresh(note)

    return VoiceNoteTextFileResponse(
        id=note.id,
        project_id=note.project_id,
        duration_seconds=note.duration_seconds,
        transcript=note.transcript,
        truncated=truncated
    )
