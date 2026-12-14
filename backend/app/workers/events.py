import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, asdict
from typing import Dict, List, Optional

from app.core.config import get_settings


PROGRESS_BY_STEP = {
    "UNDERSTANDING": 0.15,
    "STORY": 0.35,
    "VALIDATE": 0.45,
    "ILLUSTRATION": 0.75,
    "LAYOUT": 0.85,
    "AUDIO": 0.95,
    "PUBLISH": 1.0,
}


@dataclass
class JobEvent:
    job_id: str
    status: str
    step: str
    progress: float
    message: str = ""
    error_code: Optional[str] = None

    def to_json(self) -> str:
        return json.dumps(asdict(self))


class EventBus(ABC):
    @abstractmethod
    async def publish(self, event: JobEvent) -> None:
        """Publish an event."""
        pass


class RedisEventBus(EventBus):
    def __init__(self, url: Optional[str] = None) -> None:
        self._url = url or get_settings().redis_url
        self._client = None

    async def publish(self, event: JobEvent) -> None:
        import redis.asyncio as redis
        if self._client is None:
            self._client = redis.from_url(self._url)
        await self._client.publish(channel_for(event.job_id), event.to_json())


class InMemoryEventBus(EventBus):
    def __init__(self) -> None:
        self.events: Dict[str, List[JobEvent]] = {}

    async def publish(self, event: JobEvent) -> None:
        self.events.setdefault(event.job_id, []).append(event)


_event_bus: Optional[EventBus] = None


def set_event_bus(bus: Optional[EventBus]) -> None:
    """Set the global event bus."""
    global _event_bus
    _event_bus = bus


def get_event_bus() -> EventBus:
    """Get the global event bus, creating a Redis one if not set."""
    global _event_bus
    if _event_bus is None:
        _event_bus = RedisEventBus()
    return _event_bus


def channel_for(job_id: str) -> str:
    """Return the Redis channel name for a job."""
    return f"job_events:{job_id}"
