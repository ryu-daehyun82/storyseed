from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.api.deps import get_current_user
from app.models import User, Child, Series
from app.schemas.bible import SeriesCreate, SeriesResponse

router = APIRouter(prefix="/api/v1/children/{child_id}/series", tags=["series"])


def _get_owned_child(child_id: str, user: User, db: Session) -> Child:
    """Retrieve child by id, ensuring ownership and non-deleted status."""
    child = db.query(Child).filter(Child.id == child_id, Child.user_id == user.id, Child.deleted_at.is_(None)).first()
    if not child:
        raise HTTPException(status_code=404, detail="Child not found")
    return child


@router.post("/", status_code=201, response_model=SeriesResponse)
def create_series(child_id: str, body: SeriesCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Series:
    """Create a new series for the child."""
    child = _get_owned_child(child_id, user, db)
    series = Series(child_id=child.id, title=body.title, description=body.description, book_count=0)
    db.add(series)
    db.commit()
    db.refresh(series)
    return series


@router.get("/", response_model=list[SeriesResponse])
def list_series(child_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[Series]:
    """List all series for the child."""
    child = _get_owned_child(child_id, user, db)
    return db.query(Series).filter(Series.child_id == child.id).order_by(Series.created_at).all()
