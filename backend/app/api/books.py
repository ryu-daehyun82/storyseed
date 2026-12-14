from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from jose import JWTError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.imaging import thumb_key_for
from app.api.deps import get_current_user, get_token_payload, is_parent_view, require_parent_mode
from app.core.security import create_access_token, decode_token
from app.core.storage import get_storage, media_url
from app.engines.pdf_export import export_book_pdf
from app.models import (
    AudioTrack,
    Book,
    Child,
    Illustration,
    Story,
    StoryPage,
    User,
)
from app.schemas.books import BookDetail, BookPage, BookSummary, ExportResponse, ShareResponse

router = APIRouter(prefix="/api/v1", tags=["books"])
gift_router = APIRouter(tags=["gift"])

# 표지 원본이 크던 시절 19권 목록이 70MB였다. 기본 20건으로 상한을 걸어
# 파라미터를 주지 않는 호출자도 보호한다.
BOOKS_PAGE_SIZE_DEFAULT = 20
BOOKS_PAGE_SIZE_MAX = 100


def _is_parent_full(payload: dict, parent_view: bool = False) -> bool:
    """게이트가 꺼져 있으면 parent_view 쿼리로 부모 시점 조회를 허용."""
    return is_parent_view(payload, parent_view)


def _get_owned_book(book_id: str, user: User, db: Session) -> Book:
    book = (
        db.query(Book)
        .join(Child, Book.child_id == Child.id)
        .filter(
            Book.id == book_id,
            Child.user_id == user.id,
            Book.deleted_at.is_(None),
            Child.deleted_at.is_(None),
        )
        .first()
    )
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    return book


def _cover_thumb_url(cover_key: str) -> str | None:
    """표지 썸네일 URL을 규약으로 유도한다 (cover.png/webp → cover_thumb.webp).

    썸네일 키를 담을 컬럼이 없어 마이그레이션 대신 형제 키 규약을 쓴다.
    백필로 기존 `.png` 표지와 신규 `.webp` 표지 모두 형제 키 규약(cover_thumb.webp)에 따라
    썸네일이 생성되므로, `.png`·`.webp` 확장자를 가진 표지는 썸네일 URL을 유도한다.
    확장자가 없거나 키가 비면 None을 돌려주고 프런트가 cover_url로 폴백한다(하위호환).
    """
    if cover_key and cover_key.lower().endswith((".png", ".webp")):
        return media_url(thumb_key_for(cover_key))
    return None


def _seq_map(db: Session, child_id: str) -> dict[str, int]:
    """Per-child creation sequence (1-based) over all non-deleted books, oldest first."""
    rows = (
        db.query(Book.id)
        .filter(Book.child_id == child_id, Book.deleted_at.is_(None))
        .order_by(Book.created_at.asc(), Book.id.asc())
        .all()
    )
    return {row[0]: idx + 1 for idx, row in enumerate(rows)}


def _build_book_detail(db: Session, storage, book: Book) -> BookDetail:
    story = (
        db.query(Story)
        .filter(Story.project_id == book.project_id)
        .first()
    )
    if not story:
        raise HTTPException(status_code=404, detail="Story not found")

    story_pages = (
        db.query(StoryPage)
        .filter(StoryPage.story_id == story.id)
        .order_by(StoryPage.page_no)
        .all()
    )

    pages = []
    for page in story_pages:
        image_url = None
        thumb_url = None
        audio_url = None

        illustration = (
            db.query(Illustration)
            .filter(
                Illustration.story_page_id == page.id,
                Illustration.is_current == True,
            )
            .first()
        )
        if illustration:
            image_url = media_url(illustration.s3_key)
            # 기존 700행은 s3_key_thumb가 NULL → None → 프런트가 image_url로 폴백
            thumb_url = (
                media_url(illustration.s3_key_thumb) if illustration.s3_key_thumb else None
            )

        audio_track = (
            db.query(AudioTrack)
            .filter(
                AudioTrack.story_page_id == page.id,
                AudioTrack.is_current == True,
            )
            .first()
        )
        if audio_track:
            audio_url = media_url(audio_track.s3_key)

        pages.append(
            BookPage(
                page_no=page.page_no,
                text=page.text,
                image_url=image_url,
                thumb_url=thumb_url,
                audio_url=audio_url,
            )
        )

    seqs = _seq_map(db, book.child_id)
    return BookDetail(
        id=book.id,
        title=book.title,
        status=book.status,
        page_count=book.page_count,
        created_at=book.created_at,
        seq=seqs.get(book.id, 0),
        pages=pages,
    )


@router.get("/children/{child_id}/books", response_model=list[BookSummary])
def list_books(
    child_id: str,
    response: Response,
    user: User = Depends(get_current_user),
    payload: dict = Depends(get_token_payload),
    parent_view: bool = Query(False, description="부모 포털 시점 조회(게이트 개방 시 일반 토큰 허용)"),
    limit: int = Query(
        BOOKS_PAGE_SIZE_DEFAULT, ge=1, le=BOOKS_PAGE_SIZE_MAX, description="한 번에 가져올 책 수"
    ),
    offset: int = Query(0, ge=0, description="건너뛸 책 수"),
    db: Session = Depends(get_db),
):
    """자녀의 책 목록을 최신순으로 반환한다.

    - 정렬: created_at DESC, id DESC (아이 화면 최신순 — 기존 동작 그대로)
    - 페이징: limit(기본 20, 최대 100) / offset. 파라미터를 주지 않아도 동작한다(하위호환).
    - 총계: 본문은 기존과 같은 배열이라 응답 스키마가 바뀌지 않고,
      전체 개수는 `X-Total-Count`, 다음 페이지 유무는 `X-Has-More` 헤더로 전달한다.
    - 비부모 시점에서는 published 책만 보인다.
    """
    child = (
        db.query(Child)
        .filter(Child.id == child_id, Child.user_id == user.id, Child.deleted_at.is_(None))
        .first()
    )
    if not child:
        raise HTTPException(status_code=404, detail="Child not found")

    seqs = _seq_map(db, child_id)
    query = db.query(Book).filter(Book.child_id == child_id, Book.deleted_at.is_(None))
    if not _is_parent_full(payload, parent_view):
        query = query.filter(Book.status == "published")
    total = query.count()
    books = (
        query.order_by(Book.created_at.desc(), Book.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    storage = get_storage()
    summaries = []
    for book in books:
        summaries.append(
            BookSummary(
                id=book.id,
                title=book.title,
                cover_url=media_url(book.cover_s3_key),
                cover_thumb_url=_cover_thumb_url(book.cover_s3_key),
                status=book.status,
                page_count=book.page_count,
                created_at=book.created_at,
                seq=seqs.get(book.id, 0),
            )
        )
    # 총계는 헤더로 — "총 N권" 표시와 무한스크롤 종료 판정에 쓴다.
    response.headers["X-Total-Count"] = str(total)
    response.headers["X-Has-More"] = "true" if (offset + len(books)) < total else "false"
    # origin이 다른 경우(ngrok 데모 등) fetch()에서 커스텀 헤더를 읽을 수 있게 노출
    response.headers["Access-Control-Expose-Headers"] = "X-Total-Count, X-Has-More"
    return summaries


@router.get("/books/{book_id}", response_model=BookDetail)
def get_book(
    book_id: str,
    user: User = Depends(get_current_user),
    payload: dict = Depends(get_token_payload),
    parent_view: bool = Query(False),
    db: Session = Depends(get_db),
):
    """Get a book's details, hiding existence if not published for non-parent users."""
    book = _get_owned_book(book_id, user, db)
    if not _is_parent_full(payload, parent_view) and book.status != "published":
        raise HTTPException(status_code=404, detail="Book not found")
    return _build_book_detail(db, get_storage(), book)


@router.post("/books/{book_id}/approve", response_model=BookSummary)
def approve_book(
    book_id: str,
    user: User = Depends(require_parent_mode),
    db: Session = Depends(get_db),
):
    """Approve and publish a book."""
    book = _get_owned_book(book_id, user, db)
    if book.status == "published":
        raise HTTPException(status_code=409, detail="Book already published")

    now = datetime.now(timezone.utc)
    book.status = "published"
    book.approved_by = user.id
    book.approved_at = now
    book.published_at = now
    db.commit()
    db.refresh(book)

    storage = get_storage()
    seqs = _seq_map(db, book.child_id)
    return BookSummary(
        id=book.id,
        title=book.title,
        cover_url=media_url(book.cover_s3_key),
        cover_thumb_url=_cover_thumb_url(book.cover_s3_key),
        status=book.status,
        page_count=book.page_count,
        created_at=book.created_at,
        seq=seqs.get(book.id, 0),
    )


@router.post("/books/{book_id}/exports/pdf", response_model=ExportResponse)
async def export_book_pdf_endpoint(
    book_id: str,
    user: User = Depends(get_current_user),
    payload: dict = Depends(get_token_payload),
    parent_view: bool = Query(False),
    db: Session = Depends(get_db),
):
    """Export a book as PDF."""
    book = _get_owned_book(book_id, user, db)
    if not _is_parent_full(payload, parent_view) and book.status != "published":
        raise HTTPException(status_code=404, detail="Book not found")

    storage = get_storage()
    export = await export_book_pdf(db, storage, book, child_id=book.child_id)
    return ExportResponse(
        id=export.id,
        status=export.status,
        download_url=media_url(export.s3_key),
    )


@router.post("/books/{book_id}/share", response_model=ShareResponse)
def share_book(
    book_id: str,
    user: User = Depends(require_parent_mode),
    db: Session = Depends(get_db),
):
    """Create a share token for a book."""
    book = _get_owned_book(book_id, user, db)
    token = create_access_token(book.id, "share_view", 14 * 24 * 60)
    return ShareResponse(share_url=f"/gift/{token}")


@gift_router.get("/gift/{token}", response_model=BookDetail)
def get_shared_book(
    token: str,
    db: Session = Depends(get_db),
):
    """Public endpoint to view a shared book."""
    try:
        payload = decode_token(token)
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid share token")

    if payload.get("scope") != "share_view":
        raise HTTPException(status_code=401, detail="Invalid share token")

    book = (
        db.query(Book)
        .filter(
            Book.id == payload.get("sub"),
            Book.deleted_at.is_(None),
            Book.status == "published",
        )
        .first()
    )
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")

    return _build_book_detail(db, get_storage(), book)
