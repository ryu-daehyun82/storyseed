import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.security import decode_token
from app.models import Child
from app.models.creation import Project
from app.models.ops import GenerationJob
from app.workers.events import channel_for, PROGRESS_BY_STEP
from app.workers.state_machine import TERMINAL

router = APIRouter()


@router.websocket("/ws/jobs/{job_id}")
async def job_events_ws(websocket: WebSocket, job_id: str) -> None:
    await websocket.accept()

    token = websocket.query_params.get("token")
    if not token:
        await websocket.close(code=4401)
        return
    try:
        payload = decode_token(token)
    except Exception:
        await websocket.close(code=4401)
        return
    user_id = payload.get("sub")

    db = SessionLocal()
    try:
        job = (
            db.query(GenerationJob)
            .join(Project, Project.id == GenerationJob.project_id)
            .join(Child, Child.id == Project.child_id)
            .filter(
                GenerationJob.id == job_id,
                Child.user_id == user_id,
                Child.deleted_at.is_(None),
            )
            .first()
        )
    finally:
        db.close()

    if not job:
        await websocket.close(code=4404)
        return

    progress = 1.0 if job.status == "DONE" else PROGRESS_BY_STEP.get(job.status, 0.0)
    await websocket.send_text(json.dumps({
        "job_id": job.id,
        "status": job.status,
        "step": job.status if job.status in PROGRESS_BY_STEP else "",
        "progress": progress,
        "message": "current",
        "error_code": job.error_code,
    }))

    if job.status in TERMINAL:
        await websocket.close()
        return

    try:
        import redis.asyncio as redis

        client = redis.from_url(get_settings().redis_url)
        pubsub = client.pubsub()
        await pubsub.subscribe(channel_for(job_id))
    except Exception:
        await websocket.close(code=1011)
        return

    try:
        async for message in pubsub.listen():
            if message.get("type") != "message":
                continue
            data = message["data"]
            if isinstance(data, bytes):
                data = data.decode()
            await websocket.send_text(data)
            parsed = json.loads(data)
            if parsed.get("status") in TERMINAL:
                break
    except WebSocketDisconnect:
        pass
    except Exception:
        try:
            await websocket.close(code=1011)
        except Exception:
            pass
        return
    finally:
        try:
            await pubsub.unsubscribe(channel_for(job_id))
            await client.aclose()
        except Exception:
            pass

    try:
        await websocket.close()
    except Exception:
        pass
