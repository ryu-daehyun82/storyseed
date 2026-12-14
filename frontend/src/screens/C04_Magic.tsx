import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { createJob, getJob, jobWsUrl, listBooks } from '../lib/api';
import { useApp } from '../lib/store';
import { getSessionItem } from '../lib/safeStorage';

// 대기 중 미니 인터랙션 — 정답/오답 없는 가벼운 상상 놀이 (아이가 기다림을 지루해하지 않게)
const GUESSES: { emoji: string; label: string }[] = [
  { emoji: '🌊', label: '바다로 갈까?' },
  { emoji: '🌲', label: '숲으로 갈까?' },
  { emoji: '🚀', label: '하늘로 갈까?' },
];

const STAGES: { key: string; msg: string; emoji: string }[] = [
  { key: 'UNDERSTANDING', msg: '그림을 살펴보고 있어요 🔍', emoji: '🔍' },
  { key: 'STORY', msg: '이야기를 짓고 있어요 ✨', emoji: '✨' },
  { key: 'VALIDATE', msg: '이야기를 다듬고 있어요', emoji: '🪄' },
  { key: 'ILLUSTRATION', msg: '그림을 그리고 있어요 🎨', emoji: '🎨' },
  { key: 'LAYOUT', msg: '책을 엮고 있어요 📖', emoji: '📖' },
  { key: 'AUDIO', msg: '목소리를 준비해요 🎵', emoji: '🎵' },
  { key: 'PUBLISH', msg: '거의 다 됐어요!', emoji: '🌟' },
];

const DONE_STATUSES = ['DONE', 'COMPLETED', 'SUCCEEDED', 'PUBLISHED'];

// WS 종료 코드 분류
//  4401 = 서버가 인증 거부 → 재연결해도 동일, 실패 처리
//  그 외(1000 정상종료 / 1006 비정상 / iOS 백그라운드 전환 등) → HTTP 폴링으로 승계
const WS_AUTH_REJECT = 4401;

const POLL_INTERVAL_MS = 3000;
const POLL_TIMEOUT_MS = 10 * 60 * 1000; // 10분 넘게 진행 없으면 실패로 간주

export default function C04_Magic() {
  const navigate = useNavigate();
  const { draft, updateDraft, resetDraft, currentChild } = useApp();
  const [stageIdx, setStageIdx] = useState(0);
  const [failed, setFailed] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [waiting, setWaiting] = useState(false);
  const [lostJob, setLostJob] = useState(false);
  const [guess, setGuess] = useState<number | null>(null);
  const baselineRef = useRef<Set<string> | null>(null);

  const onRetry = async () => {
    const pid = draft.projectId;
    if (!pid) {
      resetDraft();
      navigate('/draw');
      return;
    }
    setRetrying(true);
    try {
      const job = await createJob(pid);
      updateDraft({ jobId: job.id });
      setAttempt((n) => n + 1);
    } catch {
      resetDraft();
      navigate('/draw');
    } finally {
      setRetrying(false);
    }
  };

  useEffect(() => {
    setFailed(false);
    setStageIdx(0);
    setWaiting(false);
    setLostJob(false);
    const jobId = draft.jobId;
    const childId = currentChild?.id;
    let ws: WebSocket | null = null;
    let timer: ReturnType<typeof setInterval> | null = null;
    let finished = false;
    let cancelled = false;
    const startedAt = Date.now();

    const stopTimer = () => {
      if (timer) {
        clearInterval(timer);
        timer = null;
      }
    };

    // TODO(book-nav): 백엔드 GET /jobs/{id} 응답에 book_id가 추가되면 목록 폴백은 제거 가능
    const finish = async () => {
      if (finished) return;
      finished = true;
      stopTimer();

      if (!jobId) {
        // 목업 책(/book/demo)으로 보내지 않는다 — 가짜 책을 진짜로 오해하게 만든다
        setWaiting(true);
        return;
      }

      try {
        const job = await getJob(jobId);
        if (job.book_id) {
          if (!cancelled) navigate(`/book/${job.book_id}`);
          return;
        }

        if (childId) {
          const books = await listBooks(childId);
          const baseline = baselineRef.current ?? new Set<string>();
          const fresh = books
            .filter((b) => !baseline.has(b.id))
            .sort((a, b) => b.created_at.localeCompare(a.created_at));
          if (fresh.length > 0) {
            if (!cancelled) navigate(`/book/${fresh[0].id}`);
            return;
          }
        }

        if (!cancelled) setWaiting(true);
      } catch {
        if (!cancelled) setWaiting(true);
      }
    };

    // 아웃라인 확정 화면으로 넘길지 판단 (확정 후 재수신 시에는 무시)
    const handleAwaitingInput = (): boolean => {
      if (!jobId) return false;
      let alreadyConfirmed = false;
      try {
        alreadyConfirmed = getSessionItem(`ss_outline_confirmed_${jobId}`) === '1';
      } catch {
        alreadyConfirmed = false;
      }
      if (alreadyConfirmed) return false;
      finished = true;
      stopTimer();
      ws?.close();
      if (!cancelled) navigate(`/chapters/${jobId}`);
      return true;
    };

    const applyStage = (stage: string) => {
      const idx = STAGES.findIndex((s) => s.key === stage.toUpperCase());
      if (idx >= 0) setStageIdx(idx);
    };

    // WS가 끊겨도 진행 상황을 놓치지 않도록 HTTP 폴링으로 승계
    const startPolling = () => {
      if (timer || finished || cancelled || !jobId) return;
      timer = setInterval(async () => {
        if (finished || cancelled) {
          stopTimer();
          return;
        }
        if (Date.now() - startedAt > POLL_TIMEOUT_MS) {
          stopTimer();
          if (!cancelled) setFailed(true);
          return;
        }
        try {
          const job = await getJob(jobId);
          const status = String(job.status ?? '').toUpperCase();
          applyStage(status);
          if (status === 'AWAITING_INPUT') {
            handleAwaitingInput();
            return;
          }
          if (DONE_STATUSES.includes(status) || job.book_id) {
            stopTimer();
            finish();
            return;
          }
          if (status === 'FAILED') {
            stopTimer();
            if (!cancelled) setFailed(true);
          }
        } catch {
          /* 일시적 네트워크 오류는 다음 주기에 재시도 */
        }
      }, POLL_INTERVAL_MS);
    };

    if (jobId && childId) {
      // 이 잡 이전에 이미 보이던 책들을 스냅샷 → 완료 후 "새로 생긴 책"을 식별
      listBooks(childId)
        .then((bs) => {
          baselineRef.current = new Set(bs.map((b) => b.id));
        })
        .catch(() => {
          baselineRef.current = new Set<string>();
        });
    }

    if (jobId) {
      // WS 메시지가 오지 않는 환경(ngrok wss 등)에서도 단계가 갱신되도록 폴링을 항상 시작
      startPolling();
      try {
        ws = new WebSocket(jobWsUrl(jobId));
      } catch {
        ws = null;
      }

      if (ws) {
        ws.onmessage = (ev) => {
          try {
            const msg = JSON.parse(String(ev.data));
            const status: string = String(msg.status ?? msg.type ?? '');
            const stage: string = String(msg.stage ?? msg.step ?? '');
            applyStage(stage);
            // 챕터 개입 단계(step=OUTLINE) — 아웃라인 확정 화면으로 이동
            if (status.toUpperCase() === 'AWAITING_INPUT') {
              if (handleAwaitingInput()) return;
            }
            if (DONE_STATUSES.includes(status.toUpperCase())) finish();
            if (status.toUpperCase() === 'FAILED') setFailed(true);
          } catch {
            /* ignore non-JSON */
          }
        };

        // 소켓 오류/종료 자체는 실패가 아니다 — 잡은 서버에서 계속 돈다.
        // 인증 거부(4401)만 즉시 실패, 나머지는 폴링으로 승계.
        ws.onerror = () => {
          if (!finished && !cancelled) startPolling();
        };
        ws.onclose = (ev) => {
          if (finished || cancelled) return;
          if (ev.code === WS_AUTH_REJECT) {
            setFailed(true);
            return;
          }
          startPolling();
        };
      }
    } else {
      // 새로고침 등으로 jobId를 잃음 — 가짜 책 대신 안내 화면
      setLostJob(true);
    }

    return () => {
      finished = true;
      cancelled = true;
      stopTimer();
      ws?.close();
    };
  }, [attempt, currentChild, draft.jobId]);

  return (
    <div className="screen">
      {lostJob ? (
        <div className="screen-center">
          <div className="empty-state">🌱</div>
          <p className="title">만들던 이야기를 찾지 못했어요</p>
          <p className="subtitle">이야기는 계속 만들어지고 있어요. 잠시 후 책장에서 확인해 주세요.</p>
          <button className="btn btn-big btn-sky" onClick={() => { resetDraft(); navigate('/shelf'); }}>
            <span className="btn-emoji">📚</span>
            <span>책장으로 가기</span>
          </button>
          <button className="btn btn-sky" onClick={() => { resetDraft(); navigate('/'); }}>
            <span className="btn-emoji">🏠</span>
            <span>집으로</span>
          </button>
        </div>
      ) : waiting ? (
        <div className="screen-center">
          <div className="empty-state">🌱</div>
          <p className="title">부모님 확인을 기다리고 있어요 🌱</p>
          <p className="subtitle">부모님이 확인하면 책장에 나타나요!</p>
          <button className="btn btn-big btn-sky" onClick={() => { resetDraft(); navigate('/shelf'); }}>
            <span className="btn-emoji">📚</span>
            <span>책장으로 가기</span>
          </button>
        </div>
      ) : !failed ? (
        <div className="screen-center">
          <div className="magic-stage">
            <span>{STAGES[stageIdx]?.emoji ?? '✨'}</span>
            <span className="sparkle" style={{ top: '8%', left: '12%' }}>✨</span>
            <span className="sparkle" style={{ top: '20%', right: '6%' }}>🌟</span>
            <span className="sparkle" style={{ bottom: '12%', left: '6%' }}>💫</span>
            <span className="sparkle" style={{ bottom: '6%', right: '14%' }}>⭐</span>
            <span className="sparkle" style={{ top: '50%', left: '-6%' }}>✨</span>
          </div>
          <p className="title">{STAGES[stageIdx]?.msg}</p>
          {draft.notices && draft.notices.length > 0 && (
            <div style={{ marginTop:'0.75rem', display:'flex', flexDirection:'column', gap:'4px' }}>
              {draft.notices.map((n) => (
                <p key={n} style={{ fontSize:'0.8rem', color:'#9aa0a6', margin:0 }}>ℹ️ {n}</p>
              ))}
            </div>
          )}
          <div className="progress-dots">
            {STAGES.map((s, i) => (
              <span key={s.key} className={i <= stageIdx ? 'dot on' : 'dot'} />
            ))}
          </div>
          <div className="fade-in" style={{ marginTop: '1.5rem', textAlign: 'center' }}>
            <p className="subtitle" style={{ fontSize: '0.95rem', color: '#888', margin: '0 0 0.6rem' }}>
              다음 장면은 어디일까? 맞혀볼래? 🤔
            </p>
            <div style={{ display: 'flex', gap: '0.6rem', justifyContent: 'center', flexWrap: 'wrap' }}>
              {GUESSES.map((g, i) => (
                <button
                  key={g.emoji}
                  type="button"
                  aria-label={g.label}
                  aria-pressed={guess === i}
                  onClick={() => setGuess(i)}
                  style={{
                    minHeight: '64px',
                    padding: '0.6rem 1rem',
                    borderRadius: 999,
                    border: 'none',
                    cursor: 'pointer',
                    fontWeight: 700,
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                    gap: '0.2rem',
                    background: guess === i ? '#7ec8e3' : '#f4f4f4',
                    color: guess === i ? '#fff' : '#444',
                  }}
                >
                  <span style={{ fontSize: '1.8rem', lineHeight: 1 }}>{g.emoji}</span>
                  <span style={{ fontSize: '0.85rem', fontWeight: 500 }}>{g.label}</span>
                </button>
              ))}
            </div>
            {guess !== null && (
              <p style={{ fontSize: '1rem', color: '#666', margin: '0.7rem 0 0' }}>
                {GUESSES[guess].emoji} 좋은 생각이야! 곧 알게 될 거야 ✨
              </p>
            )}
          </div>
        </div>
      ) : (
        <div className="screen-center">
          <div className="empty-state">🌙</div>
          <p className="title">마법이 조금 어려웠나 봐. 다시 해볼까?</p>
          <button className="btn btn-big btn-coral" onClick={onRetry} disabled={retrying}>
            <span className="btn-emoji">🔄</span>
            <span>{retrying ? '준비 중…' : '다시 만들기'}</span>
          </button>
          <button className="btn btn-sky" onClick={() => { resetDraft(); navigate('/'); }}>
            <span className="btn-emoji">🏠</span>
            <span>집으로</span>
          </button>
        </div>
      )}
    </div>
  );
}
