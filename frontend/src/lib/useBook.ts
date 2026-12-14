import { useEffect, useState } from 'react';
import { getBook as getApiBook, type BookDetail } from './api';
import { getBook as getMockBook, type Book } from './mockBook';

export function useBook(bookId: string | undefined): {
  book: Book | null;
  loading: boolean;
  error: boolean;
} {
  const resolvedId = bookId ?? 'demo';
  // 'demo' 고정 목업만 허용 — 실제 book id는 절대 목업으로 대체하지 않는다
  const mockBook = getMockBook(resolvedId);
  const [book, setBook] = useState<Book | null>(() => mockBook ?? null);
  const [loading, setLoading] = useState<boolean>(() => !mockBook);
  const [error, setError] = useState(false);

  useEffect(() => {
    if (mockBook) {
      setLoading(false);
      setError(false);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setError(false);

    getApiBook(resolvedId)
      .then((detail: BookDetail) => {
        if (cancelled) return;
        const sortedPages = [...detail.pages].sort((a, b) => a.page_no - b.page_no);
        const mappedBook: Book = {
          id: detail.id,
          title: detail.title,
          coverEmoji: '📖',
          coverColor: '#FFD54F',
          pages: sortedPages.map((p) => ({
            imageUrl: p.image_url ?? '',
            text: p.text,
            audioUrl: p.audio_url ?? undefined,
          })),
          createdAt: detail.created_at,
          seq: detail.seq,
        };
        setBook(mappedBook);
        setLoading(false);
      })
      .catch(() => {
        if (cancelled) return;
        // 목업 폴백 금지 — 실패를 실패로 드러낸다.
        // (예전엔 여기서 3쪽짜리 데모 책으로 갈아치워서 "그림이 색깔만 나온다"로 보였다)
        setBook(null);
        setError(true);
        setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [resolvedId, mockBook]);

  return { book, loading, error };
}
