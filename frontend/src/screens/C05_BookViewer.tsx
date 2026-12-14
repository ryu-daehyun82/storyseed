import { useState, useRef, useEffect } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import type { TouchEvent } from 'react';
import { useBook } from '../lib/useBook';
import { useApp } from '../lib/store';
import { formatYmdSeq } from '../lib/format';

export default function C05_BookViewer() {
  const { bookId } = useParams();
  const navigate = useNavigate();
  const { ageMode } = useApp();

  const { book, loading, error } = useBook(bookId);
  const [page, setPage] = useState(0);
  const total = book?.pages.length ?? 0;
  const current = book?.pages[page];
  const touchStartX = useRef<number | null>(null);

  const next = () => {
    setPage((p) => Math.min(p + 1, total - 1));
  };

  const prev = () => {
    setPage((p) => Math.max(p - 1, 0));
  };

  const handleTouchStart = (e: TouchEvent<HTMLDivElement>) => {
    touchStartX.current = e.touches[0]?.clientX ?? null;
  };

  const handleTouchEnd = (e: TouchEvent<HTMLDivElement>) => {
    const sx = touchStartX.current;
    touchStartX.current = null;
    const ex = e.changedTouches[0]?.clientX;
    if (sx === null || ex === undefined) return;
    const dx = ex - sx;
    if (dx < -50) {
      next();
    } else if (dx > 50) {
      prev();
    }
  };

  useEffect(() => {
    if (ageMode !== 'A') return;
    const text = book?.pages[page]?.text ?? '';
    const u = new SpeechSynthesisUtterance(text);
    u.lang = 'ko-KR';
    u.rate = 0.9;
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(u);
    return () => {
      window.speechSynthesis.cancel();
    };
  }, [page, ageMode, book]);

  useEffect(() => {
    // 다음/이전 페이지 이미지를 미리 받아두면 immutable 캐시에 남아 페이지 이동이 즉시 뜬다.
    // 앞뒤 1장씩 — 아이는 뒤로도 자주 넘긴다.
    [page - 1, page + 1].forEach((idx) => {
      if (idx >= 0 && idx < total) {
        const imageUrl = book?.pages[idx]?.imageUrl;
        if (imageUrl) {
          const img = new Image();
          img.src = imageUrl;
        }
      }
    });
  }, [page, book, total]);

  if (loading) return <div className="screen"><div className="screen-center"><p className="page-text">불러오는 중...</p></div></div>;
  if (error || !book) {
    return (
      <div className="screen">
        <div className="screen-center">
          <div className="empty-state">📖</div>
          <p className="title">책을 못 불러왔어요</p>
          <p className="subtitle">잠시 뒤에 책장에서 다시 열어볼까요?</p>
          <button className="btn btn-big btn-sky" onClick={() => navigate('/shelf')}>
            <span className="btn-emoji">📚</span>
            <span>책장으로 가기</span>
          </button>
        </div>
      </div>
    );
  }

  return (
    <div
      className="screen"
      onTouchStart={handleTouchStart}
      onTouchEnd={handleTouchEnd}
    >
      <div className="top-bar">
        <button
          className="btn btn-back"
          aria-label="뒤로"
          onClick={() => navigate('/shelf')}
        >
          ⬅️
        </button>
        <button
          className="btn btn-back"
          aria-label="들려줘"
          onClick={() => navigate(`/listen/${book.id}`)}
        >
          🎧
        </button>
      </div>

      {formatYmdSeq(book.createdAt, book.seq, '번째 이야기') && (
        <p style={{ fontSize: '0.68rem', color: '#9a9a9a', textAlign: 'center', margin: '2px 0 0' }}>
          {formatYmdSeq(book.createdAt, book.seq, '번째 이야기')}
        </p>
      )}
      <div className="book-page fade-in" key={page}>
        <img className="book-img" src={current?.imageUrl} alt="" />
        <p className="page-text">{current?.text}</p>
      </div>

      <div className="page-nav">
        <button
          className="btn btn-back"
          aria-label="이전"
          onClick={prev}
          disabled={page === 0}
        >
          ⬅️
        </button>
        <span className="page-count">
          {page + 1} / {total}
        </span>
        <button
          className="btn btn-back"
          aria-label="다음"
          onClick={next}
          disabled={page === total - 1}
        >
          ➡️
        </button>
      </div>

      {page === total - 1 && (
        <button
          className="btn btn-big btn-mint"
          onClick={() => navigate('/')}
          style={{ marginTop: '12px' }}
        >
          <span className="btn-emoji">🏠</span>
          <span>다 읽었어!</span>
        </button>
      )}
    </div>
  );
}
