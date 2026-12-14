import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { getGiftBook } from '../lib/api';
import type { BookDetail } from '../lib/api';

const GiftView: React.FC = () => {
  const { token } = useParams<{ token: string }>();
  const [book, setBook] = useState<BookDetail | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<boolean>(false);
  const [pageIndex, setPageIndex] = useState<number>(0);

  useEffect(() => {
    let cancelled = false;

    if (!token) {
      setError(true);
      setLoading(false);
      return;
    }

    getGiftBook(token)
      .then((data) => {
        if (!cancelled) {
          const sortedPages = [...data.pages].sort((a, b) => a.page_no - b.page_no);
          setBook({ ...data, pages: sortedPages });
          setLoading(false);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setError(true);
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [token]);

  if (loading) {
    return (
      <div style={{ minHeight: '100vh', background: '#faf7f2', color: '#3d3630', fontFamily: "'Pretendard', 'Apple SD Gothic Neo', sans-serif", display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', padding: '32px 16px' }}>
        <p>그림책을 펼치는 중이에요...</p>
      </div>
    );
  }

  if (error || !book) {
    return (
      <div style={{ minHeight: '100vh', background: '#faf7f2', color: '#3d3630', fontFamily: "'Pretendard', 'Apple SD Gothic Neo', sans-serif", display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', padding: '32px 16px', textAlign: 'center' }}>
        <p style={{ fontSize: 18, fontWeight: 600 }}>🔗 링크가 만료되었거나 잘못되었어요.</p>
        <p style={{ fontSize: 14, opacity: 0.7, marginTop: 8 }}>선물을 보낸 분께 새 링크를 요청해 주세요.</p>
      </div>
    );
  }

  const currentPage = book.pages[pageIndex];
  const totalPages = book.pages.length;

  const handlePrev = () => {
    if (pageIndex > 0) {
      setPageIndex(pageIndex - 1);
    }
  };

  const handleNext = () => {
    if (pageIndex < totalPages - 1) {
      setPageIndex(pageIndex + 1);
    }
  };

  return (
    <div style={{ minHeight: '100vh', background: '#faf7f2', color: '#3d3630', fontFamily: "'Pretendard', 'Apple SD Gothic Neo', sans-serif", display: 'flex', flexDirection: 'column', alignItems: 'center', padding: '32px 16px' }}>
      <p style={{ fontSize: 13, letterSpacing: 1, opacity: 0.6, margin: 0 }}>선물받은 그림책</p>
      <h1 style={{ fontSize: 22, fontWeight: 700, margin: '4px 0 24px', textAlign: 'center' }}>{book.title}</h1>

      <div style={{ background: '#fff', borderRadius: 16, boxShadow: '0 4px 24px rgba(0,0,0,0.08)', padding: 24, maxWidth: 480, width: '100%' }}>
        {currentPage.image_url && (
          <img src={currentPage.image_url} alt="" style={{ width: '100%', borderRadius: 12, marginBottom: 16 }} />
        )}
        <p style={{ fontSize: 17, lineHeight: 1.7, whiteSpace: 'pre-wrap', margin: 0 }}>{currentPage.text}</p>
      </div>

      <div style={{ marginTop: 20, display: 'flex', gap: 16, alignItems: 'center' }}>
        <button
          onClick={handlePrev}
          disabled={pageIndex === 0}
          style={{
            padding: '10px 20px',
            borderRadius: 999,
            border: '1px solid #d8d0c5',
            background: '#fff',
            cursor: pageIndex === 0 ? 'default' : 'pointer',
            fontSize: 15,
            opacity: pageIndex === 0 ? 0.4 : 1,
          }}
        >
          이전
        </button>
        <span style={{ fontSize: 14, opacity: 0.7 }}>{pageIndex + 1} / {totalPages}</span>
        <button
          onClick={handleNext}
          disabled={pageIndex === totalPages - 1}
          style={{
            padding: '10px 20px',
            borderRadius: 999,
            border: '1px solid #d8d0c5',
            background: '#fff',
            cursor: pageIndex === totalPages - 1 ? 'default' : 'pointer',
            fontSize: 15,
            opacity: pageIndex === totalPages - 1 ? 0.4 : 1,
          }}
        >
          다음
        </button>
      </div>

      <p style={{ marginTop: 32, fontSize: 12, opacity: 0.5 }}>StorySeed — 아이의 그림에서 태어난 이야기</p>
    </div>
  );
};

export default GiftView;
