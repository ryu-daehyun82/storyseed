"""쪽 텍스트 수정 — 생성된 책의 문장을 고친다.

왜 필요한가 — 정식 생성이 24분이라, 한 문장이 어색하다고 처음부터 다시 만들 수 없다.
아이 이름이나 설정이 틀렸을 때 특히 그렇다. 지금까지는 개입 지점이 아웃라인 선택
한 번뿐이었고 그 뒤로는 손댈 방법이 없었다.

삽화는 여기서 다시 그리지 않는다. 텍스트만 바뀌면 그림과 어긋날 수 있으므로
illustration_stale 로 표시해 호출자가 재생성을 결정하게 한다.
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import require_parent_mode
from app.core.db import get_db
from app.models import Book, Child, Project, Story, StoryPage, User
from app.schemas.pages import PageResponse, PageTextUpdateRequest

router = APIRouter(prefix="/api/v1", tags=["pages"])


def _get_owned_page(page_id: str, user: User, db: Session) -> StoryPage:
    """내 아이의 쪽인지 확인한다. 남의 책을 고치게 두면 안 된다."""
    page = (
        db.query(StoryPage)
        .join(Story, StoryPage.story_id == Story.id)
        .join(Project, Story.project_id == Project.id)
        .join(Child, Project.child_id == Child.id)
        .filter(
            StoryPage.id == page_id,
            Child.user_id == user.id,
            Child.deleted_at.is_(None),
            Project.deleted_at.is_(None),
        )
        .first()
    )
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    return page


def _published_book_exists(db: Session, story: Story) -> bool:
    """이미 출간(승인)된 책이면 본문을 바꾸지 않는다 — 공유된 PDF 와 어긋난다."""
    return (
        db.query(Book)
        .filter(Book.project_id == story.project_id, Book.status == "published",
                Book.deleted_at.is_(None))
        .first()
        is not None
    )


def _to_response(page: StoryPage) -> PageResponse:
    brief = page.scene_brief or {}
    edit = brief.get("text_edit") or {}
    return PageResponse(
        id=page.id,
        page_no=page.page_no,
        text=page.text,
        edited=bool(edit),
        edited_at=edit.get("at"),
        illustration_stale=bool(edit.get("illustration_stale")),
    )


@router.patch("/pages/{page_id}", response_model=PageResponse)
def update_page_text(
    page_id: str,
    body: PageTextUpdateRequest,
    user: User = Depends(require_parent_mode),
    db: Session = Depends(get_db),
) -> PageResponse:
    """쪽의 낭독 텍스트를 고친다(부모 모드 전용)."""
    page = _get_owned_page(page_id, user, db)
    story = db.query(Story).filter_by(id=page.story_id).first()
    if story is not None and _published_book_exists(db, story):
        raise HTTPException(status_code=409, detail="Published book cannot be edited")

    new_text = body.text.strip()
    if not new_text:
        raise HTTPException(status_code=422, detail="text is empty")
    if new_text == page.text:
        return _to_response(page)

    # 수정 이력을 scene_brief 에 남긴다 — 컬럼을 늘리지 않고도 "사람이 고쳤다"를 보존한다.
    # 삽화는 여전히 옛 문장을 그린 것이므로 stale 로 표시한다.
    brief = dict(page.scene_brief or {})
    brief["text_edit"] = {
        "at": datetime.now(timezone.utc).isoformat(),
        "by": user.id,
        "previous": page.text,
        "illustration_stale": True,
    }
    page.scene_brief = brief
    page.text = new_text
    db.add(page)
    db.commit()
    db.refresh(page)
    return _to_response(page)
