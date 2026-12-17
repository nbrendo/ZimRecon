"""Audit events. A repeated action (same event_key) is recorded once."""
import uuid

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .db import AuditEvent, now


def event(action: str, entity_type: str, entity_id, *, key: str | None = None, actor: str = "system",
          actor_type: str = "SYSTEM", detail: dict | None = None) -> dict:
    return {"event_key": key or str(uuid.uuid4()), "ts": now(), "actor": actor, "actor_type": actor_type,
            "action": action, "entity_type": entity_type, "entity_id": str(entity_id), "detail": detail or {}}


def record(session: Session, events: list[dict]) -> None:
    for start in range(0, len(events), 2000):
        session.execute(insert(AuditEvent).on_conflict_do_nothing(index_elements=["event_key"]),
                        events[start:start + 2000])
