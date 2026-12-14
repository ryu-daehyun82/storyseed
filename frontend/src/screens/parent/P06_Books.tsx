import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { getChildren, listBooksPage, ApiError } from '../../lib/api';
import type { BookSummary } from '../../lib/api';
import { useApp } from '../../lib/store';
import { formatYmd } from '../../lib/format';

// 부모는 관리 목적이라 한 번에 조금 더 많이 본다.
const PAGE_SIZE = 20;

interface BookItem {
  book: BookSummary;
  childNickname: string;
  childId: string | number;
}

export default function P06_Books() {
  const navigate = useNavigate();
  const { parentToken, setParentToken } = useApp();
  const [books, setBooks] = useState<BookItem[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<boolean>(false);
  const [page, setPage] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [total, setTotal] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);

  const fetchPage = async (pageIndex: number) => {
    const children = await getChildren();
    const results = await Promise.all(
      children.map(async (child) => {
        const childPage = await listBooksPage(child.id, {
          limit: PAGE_SIZE,
          offset: pageIndex * PAGE_SIZE,
          parentToken: parentToken ?? undefined,
        });
        return {
          items: childPage.items.map((book) => ({
            book,
            childNickname: child.nickname,
            childId: child.id,
          })),
          hasMore: childPage.hasMore,
          total: childPage.total,
        };
      })
    );
    const items = results.flatMap((r) => r.items);
    items.sort((a, b) => new Date(b.book.created_at).getTime() - new Date(a.book.created_at).getTime());
    // 자녀별로 페이지를 각각 넘기므로 한 명이라도 더 있으면 계속 넘긴다
    const anyHasMore = results.some((r) => r.hasMore);
    const totalCount = results.reduce((sum, r) => sum + r.total, 0);
    return { items, hasMore: anyHasMore, total: totalCount };
  };

  useEffect(() => {
    let cancelled = false;
    const fetchBooks = async () => {
      if (!parentToken) {
        navigate('/parent/gate');
        return;
      }
      try {
        setLoading(true);
        setLoadError(false);
        const res = await fetchPage(0);
        if (!cancelled) {
          setBooks(res.items);
          setPage(0);
          setHasMore(res.hasMore);
          setTotal(res.total);
        }
      } catch (err) {
        if (!cancelled) {
          if (err instanceof ApiError && err.status === 401) {
            setParentToken(null);
            navigate('/parent/gate');
            return;
          }
          setLoadError(true);
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    };
    fetchBooks();
    return () => {
      cancelled = true;
    };
  }, [parentToken, navigate, setParentToken]);

  const loadMore = async () => {
    if (loadingMore || !hasMore) return;
    setLoadingMore(true);
    const next = page + 1;
    try {
      const res = await fetchPage(next);
      setBooks((prev) => [...prev, ...res.items]);
      setPage(next);
      setHasMore(res.hasMore);
      setTotal(res.total);
    } catch {
      // 이미 불러온 목록은 그대로 두고 추가 로드만 멈춘다
      setHasMore(false);
    } finally {
      setLoadingMore(false);
    }
  };

  return (
    <div>
      <h1 className="parent-title">책 보관함</h1>
      <p className="parent-subtitle">아이가 만든 그림책이 여기에 모여요.</p>
      {loading ? (
        <p className="parent-hint">불러오는 중...</p>
      ) : loadError ? (
        <p className="parent-error">목록을 불러오지 못했어요.</p>
      ) : books.length === 0 ? (
        <div className="parent-empty">생성된 책이 여기에 모여요. 아이와 함께 첫 이야기를 만들어 보세요.</div>
      ) : (
        <>
          {total > 0 && <p className="parent-hint">총 {total}권</p>}
          <div className="parent-list">
            {books.map(({ book, childNickname, childId }) => (
              <div key={book.id} className="parent-card">
                <div className="parent-card-row">
                  <img
                    src={book.cover_thumb_url ?? book.cover_url}
                    alt=""
                    loading="lazy"
                    decoding="async"
                    style={{ width: 48, height: 48, borderRadius: 8, objectFit: 'cover' }}
                    onError={(e) => {
                      // 썸네일이 없는 기존 책이면 원본 표지로 한 번만 폴백
                      const el = e.currentTarget;
                      if (el.dataset.fallback === '1') return;
                      el.dataset.fallback = '1';
                      el.src = book.cover_url;
                    }}
                  />
                  <div style={{ flex: 1 }}>
                    <strong>{book.title}</strong>
                    <p className="parent-hint">
                      {childNickname} · {book.page_count}쪽
                    </p>
                    <p className="parent-hint">
                      {[formatYmd(book.created_at), book.seq ? `#${book.seq}` : ''].filter(Boolean).join(' · ')}
                    </p>
                  </div>
                  <span className="parent-tag">
                    {book.status === 'published' ? '공개됨' : book.status === 'review' ? '승인 대기' : book.status}
                  </span>
                  <button
                    type="button"
                    className="parent-btn ghost"
                    onClick={() => navigate(`/parent/artworks?child=${childId}`)}
                    style={{ marginLeft: 8, fontSize: '0.85rem', padding: '4px 10px' }}
                  >
                    🎨 그림 보기
                  </button>
                </div>
              </div>
            ))}
          </div>
          {hasMore && (
            <button type="button" className="parent-btn ghost" style={{ marginTop: 12 }} disabled={loadingMore} onClick={loadMore}>
              {loadingMore ? '불러오는 중...' : '더 보기'}
            </button>
          )}
        </>
      )}
    </div>
  );
}
