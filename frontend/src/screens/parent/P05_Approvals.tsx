import { useEffect, useRef, useState, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { getChildren, listBooks, approveBook, exportPdf, shareBook, ApiError } from '../../lib/api';
import type { BookSummary } from '../../lib/api';
import { useApp } from '../../lib/store';
import { formatYmd } from '../../lib/format';

interface ApprovalItem {
  book: BookSummary;
  childNickname: string;
}

interface ToastState {
  msg: string;
}

export default function P05_Approvals() {
  const navigate = useNavigate();
  const { parentToken, setParentToken } = useApp();
  const [approvals, setApprovals] = useState<ApprovalItem[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<boolean>(false);
  const [toast, setToast] = useState<ToastState | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const toastTimer = useRef<number | undefined>(undefined);

  useEffect(() => {
    let cancelled = false;
    const fetchApprovals = async () => {
      if (!parentToken) {
        navigate('/parent/gate');
        return;
      }
      try {
        setLoading(true);
        setLoadError(false);
        const children = await getChildren();
        const results = await Promise.all(
          children.map(async (child) => {
            const books = await listBooks(child.id, parentToken);
            return books
              .filter((book) => book.status === 'review')
              .map((book) => ({ book, childNickname: child.nickname }));
          })
        );
        if (!cancelled) {
          const merged = results.flat();
          merged.sort((a, b) => new Date(b.book.created_at).getTime() - new Date(a.book.created_at).getTime());
          setApprovals(merged);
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
    fetchApprovals();
    return () => {
      cancelled = true;
    };
  }, [parentToken, navigate, setParentToken]);

  useEffect(() => {
    return () => {
      if (toastTimer.current) {
        window.clearTimeout(toastTimer.current);
      }
    };
  }, []);

  const showToast = useCallback((msg: string) => {
    setToast({ msg });
    if (toastTimer.current) {
      window.clearTimeout(toastTimer.current);
    }
    toastTimer.current = window.setTimeout(() => {
      setToast(null);
    }, 2500);
  }, []);

  const handleApprove = async (item: ApprovalItem) => {
    if (!parentToken || busyId) return;
    setBusyId(item.book.id);
    try {
      await approveBook(item.book.id, parentToken);
      setApprovals((prev) => prev.filter((x) => x.book.id !== item.book.id));
      showToast('승인했어요 — 아이 책장에 공개돼요');
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setApprovals((prev) => prev.filter((x) => x.book.id !== item.book.id));
        showToast('이미 승인된 책이에요');
      } else if (err instanceof ApiError && err.status === 401) {
        setParentToken(null);
        navigate('/parent/gate');
      } else {
        showToast('승인에 실패했어요');
      }
    } finally {
      setBusyId(null);
    }
  };

  const handlePdf = async (item: ApprovalItem) => {
    if (busyId) return;
    setBusyId(item.book.id);
    try {
      const result = await exportPdf(item.book.id);
      window.open(result.download_url, '_blank');
    } catch {
      showToast('PDF 준비에 실패했어요');
    } finally {
      setBusyId(null);
    }
  };

  const handleShare = async (item: ApprovalItem) => {
    if (!parentToken || busyId) return;
    setBusyId(item.book.id);
    try {
      const result = await shareBook(item.book.id, parentToken);
      const url = `${window.location.origin}${result.share_url}`;
      await navigator.clipboard.writeText(url);
      showToast('선물 링크를 복사했어요');
    } catch {
      showToast('링크 만들기에 실패했어요');
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div>
      <h1 className="parent-title">승인 대기</h1>
      <p className="parent-subtitle">부모 승인이 켜져 있으면 완성된 책이 먼저 이곳에 도착해요.</p>
      {loading ? (
        <p className="parent-hint">불러오는 중...</p>
      ) : loadError ? (
        <p className="parent-error">목록을 불러오지 못했어요.</p>
      ) : approvals.length === 0 ? (
        <div className="parent-empty">지금은 승인을 기다리는 책이 없어요.</div>
      ) : (
        <div>
          {approvals.map((item) => (
            <div key={item.book.id} className="parent-card">
              <div className="parent-card-row">
                <img
                  src={item.book.cover_thumb_url ?? item.book.cover_url}
                  alt=""
                  loading="lazy"
                  decoding="async"
                  style={{ width: 48, height: 48, borderRadius: 8, objectFit: 'cover' }}
                  onError={(e) => {
                    // 썸네일이 없는 기존 책이면 원본 표지로 한 번만 폴백
                    const el = e.currentTarget;
                    if (el.dataset.fallback === '1') return;
                    el.dataset.fallback = '1';
                    el.src = item.book.cover_url;
                  }}
                />
                <div style={{ flex: 1 }}>
                  <strong>{item.book.title}</strong>
                  <p className="parent-hint">
                    {item.childNickname} · {item.book.page_count}쪽
                  </p>
                  <p className="parent-hint">
                    {[formatYmd(item.book.created_at), item.book.seq ? `#${item.book.seq}` : ''].filter(Boolean).join(' · ')}
                  </p>
                </div>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  <button
                    className="parent-btn primary"
                    disabled={busyId !== null}
                    onClick={() => handleApprove(item)}
                  >
                    승인
                  </button>
                  <button
                    className="parent-btn ghost"
                    disabled={busyId !== null}
                    onClick={() => handlePdf(item)}
                  >
                    PDF 받기
                  </button>
                  <button
                    className="parent-btn ghost"
                    disabled={busyId !== null}
                    onClick={() => handleShare(item)}
                  >
                    선물 링크
                  </button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
      {toast && (
        <div
          style={{
            position: 'fixed',
            bottom: 24,
            left: '50%',
            transform: 'translateX(-50%)',
            background: '#333',
            color: '#fff',
            padding: '10px 18px',
            borderRadius: 12,
            zIndex: 50,
          }}
        >
          {toast.msg}
        </div>
      )}
    </div>
  );
}
