import { useNavigate } from 'react-router-dom';
import { useEffect, useState } from 'react';
import { useApp } from '../lib/store';
import { listBooksPage } from '../lib/api';
import type { BookSummary } from '../lib/api';
import { formatYmdSeq } from '../lib/format';

// 실제 발행된 책만 보여준다 — 샘플(mock) 폴백 금지(가짜 책을 진짜로 오해하게 만든다)

// 2열 그리드 6줄 — 첫 화면에서 스크롤 한두 번이면 끝나는 양
const PAGE_SIZE = 12;

interface ShelfBook {
  id: string;
  title: string;
  coverUrl?: string;
  thumbUrl?: string;
  coverEmoji?: string;
  coverColor?: string;
  createdAt?: string;
  seq?: number;
}

function toShelfBook(s: BookSummary): ShelfBook {
  return {
    id: s.id,
    title: s.title,
    coverUrl: s.cover_url,
    thumbUrl: s.cover_thumb_url ?? undefined,
    createdAt: s.created_at,
    seq: s.seq,
  };
}

export default function C07_Bookshelf() {
  const navigate = useNavigate();
  const { currentChild } = useApp();
  const [books, setBooks] = useState<ShelfBook[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [total, setTotal] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);

  useEffect(() => {
    let cancelled = false;

    async function loadBooks() {
      if (!currentChild) {
        setBooks([]);
        setLoadFailed(false);
        setLoading(false);
        return;
      }

      try {
        const page = await listBooksPage(currentChild.id, { limit: PAGE_SIZE, offset: 0 });
        if (cancelled) return;
        if (!page.items || page.items.length === 0) {
          setBooks([]);
          setLoadFailed(false);
        } else {
          setBooks(page.items.map(toShelfBook));
          setLoadFailed(false);
        }
        setHasMore(page.hasMore);
        setTotal(page.total);
      } catch {
        if (!cancelled) {
          setBooks([]);
          setLoadFailed(true);
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    loadBooks();
    return () => {
      cancelled = true;
    };
  }, [currentChild]);

  async function loadMore() {
    if (!currentChild || loadingMore || !hasMore) return;

    setLoadingMore(true);
    try {
      const page = await listBooksPage(currentChild.id, {
        limit: PAGE_SIZE,
        offset: books.length,
      });
      setBooks((prev) => [...prev, ...page.items.map(toShelfBook)]);
      setHasMore(page.hasMore);
      setTotal(page.total);
    } catch {
      // 이미 보고 있던 책이 사라지면 안 된다 — 목록은 그대로 두고 더 보기만 멈춘다
      setHasMore(false);
    } finally {
      setLoadingMore(false);
    }
  }

  if (loading) {
    return (
      <div className="screen">
        <div className="top-bar">
          <button
            className="btn btn-back"
            aria-label="집으로"
            onClick={() => navigate('/')}
          >
            ⬅️
          </button>
          <p className="title">📚 내 책장</p>
          <span style={{ width: '64px' }} />
        </div>
        <div className="screen-center">
          <p className="page-text">불러오는 중...</p>
        </div>
      </div>
    );
  }

  return (
    <div className="screen">
      <div className="top-bar">
        <button
          className="btn btn-back"
          aria-label="집으로"
          onClick={() => navigate('/')}
        >
          ⬅️
        </button>
        <p className="title">📚 내 책장</p>
        <span style={{ width: '64px' }} />
      </div>

      {books.length === 0 ? (
        <div className="screen-center">
          <div className="empty-state">
            <div style={{ fontSize: '4rem' }}>🌱</div>
            <p className="title">{loadFailed ? '책을 불러오지 못했어요' : '아직 만든 책이 없어요'}</p>
            <button className="btn btn-big btn-coral" onClick={() => navigate('/draw')}>
              <span className="btn-emoji">✏️</span>
              <span>이야기 만들기</span>
            </button>
          </div>
        </div>
      ) : (
        <>
          {total > 0 && (
            <p style={{ fontSize: '0.85rem', color: '#8a8a8a', textAlign: 'center', marginTop: '16px' }}>
              📚 모두 {total}권
            </p>
          )}
          <div className="book-grid fade-in" style={{ marginTop: '16px' }}>
            {books.map((b) => (
              <button
                key={b.id}
                type="button"
                className="book-cover"
                style={b.coverUrl ? { border: 'none', font: 'inherit' } : { background: b.coverColor, border: 'none', font: 'inherit' }}
                onClick={() => navigate(`/book/${b.id}`)}
              >
                {b.coverUrl ? (
                  <img
                    src={b.thumbUrl ?? b.coverUrl}
                    alt=""
                    loading="lazy"
                    decoding="async"
                    style={{ width: '100%', height: '70%', objectFit: 'cover', borderRadius: 12 }}
                    onError={(e) => {
                      // 썸네일이 없는 기존 책이면 원본 표지로 한 번만 폴백
                      const el = e.currentTarget;
                      if (el.dataset.fallback === '1' || !b.coverUrl) return;
                      el.dataset.fallback = '1';
                      el.src = b.coverUrl;
                    }}
                  />
                ) : (
                  <span>{b.coverEmoji}</span>
                )}
                <span className="book-title">{b.title}</span>
                {formatYmdSeq(b.createdAt, b.seq, '번째 이야기') && (
                  <span style={{ fontSize: '0.72rem', color: '#8a8a8a', marginTop: 2 }}>
                    {formatYmdSeq(b.createdAt, b.seq, '번째 이야기')}
                  </span>
                )}
              </button>
            ))}
          </div>
          {hasMore && (
            <button
              className="btn btn-big btn-mint"
              style={{ marginTop: '16px' }}
              disabled={loadingMore}
              onClick={loadMore}
            >
              <span className="btn-emoji">📖</span>
              <span>{loadingMore ? '가져오는 중...' : '더 보기'}</span>
            </button>
          )}
          <button
            className="btn btn-big btn-mint"
            style={{ marginTop: '20px' }}
            onClick={() => navigate('/draw')}
          >
            <span className="btn-emoji">✏️</span>
            <span>새 이야기</span>
          </button>
        </>
      )}
    </div>
  );
}
