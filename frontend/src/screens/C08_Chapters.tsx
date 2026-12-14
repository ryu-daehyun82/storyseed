import { useEffect, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { confirmOutline, getOutline } from '../lib/api';
import type { Intervention, InterventionBy, OutlineChapter } from '../lib/api';
import { BEAT_EMOJI } from '../lib/mockOutline';
import { setSessionItem } from '../lib/safeStorage';
import { useApp } from '../lib/store';

interface ChapterState {
  choiceId: string | null;
  passed: boolean;
  text: string;
  by: InterventionBy;
  writeOpen: boolean;
}

const DEFAULT_STATE: ChapterState = {
  choiceId: null,
  passed: false,
  text: '',
  by: 'parent', // 기본은 "부모가 대신" — 내용 축은 아이 우선이지만 입력 주체 기본값은 부모
  writeOpen: false,
};

export default function C08_Chapters() {
  const navigate = useNavigate();
  const { jobId } = useParams();
  const jid = jobId ?? 'mock';
  const { ageMode } = useApp();
  const isModeA = ageMode === 'A';

  const [chapters, setChapters] = useState<OutlineChapter[]>([]);
  const [loading, setLoading] = useState(true);
  const [states, setStates] = useState<Record<number, ChapterState>>({});
  const [recordingIndex, setRecordingIndex] = useState<number | null>(null);
  const [voiceNotices, setVoiceNotices] = useState<Record<number, string>>({});
  const [submitting, setSubmitting] = useState(false);
  const [showConfirmPanel, setShowConfirmPanel] = useState(false);
  const [soundEnabled, setSoundEnabled] = useState(true);

  const mediaStreamsRef = useRef<MediaStream[]>([]);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const autoSpokenRef = useRef(false);

  const getState = (index: number): ChapterState => states[index] ?? DEFAULT_STATE;

  const patchState = (index: number, patch: Partial<ChapterState>) => {
    setStates((prev) => ({
      ...prev,
      [index]: { ...(prev[index] ?? DEFAULT_STATE), ...patch },
    }));
  };

  const cancelSpeech = () => {
    if (typeof window === 'undefined' || !('speechSynthesis' in window)) return;
    try {
      window.speechSynthesis.cancel();
    } catch {
      // ignore
    }
  };

  const speak = (text: string, cancelFirst = true) => {
    if (!soundEnabled || typeof window === 'undefined' || !('speechSynthesis' in window)) return;
    try {
      if (cancelFirst) window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(text);
      utter.lang = 'ko-KR';
      utter.rate = 0.9;
      window.speechSynthesis.speak(utter);
    } catch {
      // SpeechSynthesis 미지원 브라우저 — 조용히 건너뜀
    }
  };

  useEffect(() => {
    let active = true;
    getOutline(jid).then((data) => {
      if (!active) return;
      setChapters(data.chapters);
      setLoading(false);
    });

    return () => {
      active = false;
      mediaStreamsRef.current.forEach((stream) => {
        stream.getTracks().forEach((track) => track.stop());
      });
      mediaStreamsRef.current = [];
      cancelSpeech();
    };
  }, [jid]);

  // 모드 A(3~5세): 글을 못 읽으므로 챕터 요약을 한 번만 읽어 줌
  useEffect(() => {
    if (!loading && isModeA && chapters.length > 0 && !autoSpokenRef.current) {
      autoSpokenRef.current = true;
      if (soundEnabled) {
        for (const ch of chapters) {
          speak(`${ch.title}. ${ch.summary}`, false);
        }
      }
    }
  }, [loading, isModeA, chapters, soundEnabled]);

  const handleOptionClick = (chapter: OutlineChapter, optId: string) => {
    const st = getState(chapter.index);
    if (st.passed) patchState(chapter.index, { passed: false, choiceId: optId });
    else if (st.choiceId === optId) patchState(chapter.index, { choiceId: null });
    else patchState(chapter.index, { choiceId: optId });
  };

  const handlePassClick = (chapter: OutlineChapter) => {
    patchState(chapter.index, { passed: true, choiceId: null });
  };

  const handleSpeakChapter = (ch: OutlineChapter) => {
    speak(`${ch.title}. ${ch.summary}`);
  };

  const handleRecordClick = async (chapter: OutlineChapter) => {
    if (recordingIndex === chapter.index) {
      if (mediaRecorderRef.current && mediaRecorderRef.current.state !== 'inactive') {
        mediaRecorderRef.current.stop();
      }
      setRecordingIndex(null);
      return;
    }

    // 한 번에 한 챕터만 녹음
    if (mediaRecorderRef.current && mediaRecorderRef.current.state !== 'inactive') {
      mediaRecorderRef.current.stop();
    }
    setRecordingIndex(chapter.index);

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaStreamsRef.current.push(stream);
      const mediaRecorder = new MediaRecorder(stream);
      const chunks: BlobPart[] = [];

      mediaRecorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunks.push(e.data);
      };

      mediaRecorder.onstop = () => {
        stream.getTracks().forEach((track) => track.stop());
        // TODO(voice-intervention): 백엔드 STT 연동 후 녹음본을 intervention.text로 전송
        setVoiceNotices((prev) => ({
          ...prev,
          [chapter.index]: '🎤 목소리 개입은 곧 만나요! 지금은 ⌨️ 쓰기로 알려 주세요.',
        }));
        setRecordingIndex(null);
      };

      mediaRecorderRef.current = mediaRecorder;
      mediaRecorder.start();
    } catch {
      setRecordingIndex(null);
      setVoiceNotices((prev) => ({ ...prev, [chapter.index]: '마이크가 부끄러운가 봐요 🎈' }));
    }
  };

  const hasIntervention = (chapter: OutlineChapter): boolean => {
    const st = getState(chapter.index);
    return st.choiceId !== null || st.text.trim() !== '';
  };

  const handleSubmit = async () => {
    if (submitting) return;
    setSubmitting(true);

    // 통과(passed)·미개입 챕터는 제외 → 전부 통과하면 빈 배열
    const interventions: Intervention[] = chapters
      .filter((ch) => hasIntervention(ch))
      .map((ch) => {
        const st = getState(ch.index);
        const text = st.text.trim();
        const by: InterventionBy = text ? st.by : 'child';
        return {
          chapter_index: ch.index,
          choice_id: st.choiceId,
          text: text || null,
          by,
        };
      });

    await confirmOutline(jid, interventions);
    cancelSpeech();
    // C04_Magic이 확정 후 AWAITING_INPUT 재수신 시 다시 여기로 튕기지 않도록 표시
    try {
      setSessionItem(`ss_outline_confirmed_${jid}`, '1');
    } catch {
      // private mode — ignore
    }
    navigate('/magic');
  };

  const interventionSummaryLines = chapters.filter(hasIntervention).map((ch) => {
    const st = getState(ch.index);
    const label = st.choiceId
      ? ch.options.find((o) => o.id === st.choiceId)?.label ?? ''
      : st.text
        ? `✍️ ${st.text.trim().slice(0, 20)}${st.text.trim().length > 20 ? '…' : ''}`
        : '';
    return `${BEAT_EMOJI[ch.beat]} ${ch.title} → ${label}`;
  });

  const summaryLines =
    interventionSummaryLines.length > 0
      ? interventionSummaryLines.slice(0, 3)
      : ['그냥 이대로 만들어요 ✨'];
  const extraCount = interventionSummaryLines.length - 3;

  if (loading) {
    return (
      <div className="screen">
        <div className="screen-center">
          <div className="empty-state">✏️</div>
          <p className="title">이야기 뼈대를 그리고 있어요 ✏️</p>
        </div>
      </div>
    );
  }

  return (
    <div className="screen" style={{ position: 'relative' }}>
      <div className="top-bar">
        <button type="button" className="btn btn-back" aria-label="뒤로" onClick={() => navigate(-1)}>
          ⬅️
        </button>
        {isModeA && (
          <button
            type="button"
            className="btn"
            aria-label={soundEnabled ? '소리 끄기' : '소리 켜기'}
            onClick={() => {
              cancelSpeech();
              setSoundEnabled((prev) => !prev);
            }}
            style={{ marginLeft: 'auto' }}
          >
            {soundEnabled ? '🔇 소리 끄기' : '🔊 소리 켜기'}
          </button>
        )}
      </div>

      <div style={{ padding: '1rem', paddingBottom: '0' }}>
        <h1 className="title" style={{ fontSize: '1.4rem', margin: 0 }}>
          🌈 이야기를 어떻게 만들까?
        </h1>
        {!isModeA && (
          <p className="subtitle" style={{ fontSize: '0.95rem', margin: '0.5rem 0', color: '#888' }}>
            고르고 싶은 것만 골라도 돼요. 그냥 넘어가도 좋아요!
          </p>
        )}
      </div>

      <div
        className="fade-in"
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: '0 1rem 10rem',
          display: 'flex',
          flexDirection: 'column',
          gap: '1rem',
          marginTop: '1rem',
        }}
      >
        {chapters.map((ch) => {
          const st = getState(ch.index);
          const selected = st.choiceId;
          const borderColor = hasIntervention(ch) ? '#ffb3a7' : '#eee';

          return (
            <div
              key={ch.index}
              style={{
                borderRadius: '1.25rem',
                border: '3px solid',
                borderColor,
                background: '#fff',
                padding: '1rem',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', marginBottom: '0.5rem' }}>
                <div
                  style={{
                    width: '3rem',
                    height: '3rem',
                    borderRadius: '50%',
                    background: '#fff3f0',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    flexShrink: 0,
                  }}
                >
                  <span style={{ fontSize: '1.8rem' }}>{BEAT_EMOJI[ch.beat]}</span>
                </div>
                {!isModeA && (
                  <span style={{ fontSize: '1rem', fontWeight: 700, color: '#888' }}>{ch.beat}</span>
                )}
                <h2 style={{ margin: 0, fontSize: '1.15rem', fontWeight: 700, flex: 1 }}>{ch.title}</h2>
              </div>

              <div style={{ display: 'flex', alignItems: 'flex-start', gap: '0.5rem', marginBottom: '0.75rem' }}>
                <p
                  style={{
                    margin: 0,
                    fontSize: isModeA ? '1.15rem' : '1.05rem',
                    lineHeight: 1.6,
                    color: '#444',
                    flex: 1,
                  }}
                >
                  {ch.summary}
                </p>
                {isModeA && (
                  <button
                    type="button"
                    className="btn"
                    aria-label={`${ch.title} 요약 듣기`}
                    onClick={() => handleSpeakChapter(ch)}
                    style={{ fontSize: '1.2rem', padding: '0.25rem 0.5rem' }}
                  >
                    🔊
                  </button>
                )}
              </div>

              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.6rem', marginBottom: '0.75rem' }}>
                {ch.options.map((opt) => {
                  const isSelected = selected === opt.id;
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      aria-pressed={isSelected}
                      aria-label={`${opt.emoji} ${opt.label}`}
                      onClick={() => handleOptionClick(ch, opt.id)}
                      style={{
                        minHeight: isModeA ? '72px' : '56px',
                        padding: '0.7rem 1rem',
                        borderRadius: 999,
                        fontSize: isModeA ? '1.35rem' : '1.05rem',
                        fontWeight: 700,
                        cursor: 'pointer',
                        border: 'none',
                        background: isSelected ? '#ff8a7a' : '#f4f4f4',
                        color: isSelected ? '#fff' : '#444',
                        display: 'flex',
                        flexDirection: isModeA ? 'column' : 'row',
                        alignItems: 'center',
                        justifyContent: 'center',
                        gap: '0.25rem',
                      }}
                    >
                      <span style={{ fontSize: isModeA ? '2rem' : '1.2rem', lineHeight: 1 }}>{opt.emoji}</span>
                      <span style={{ fontSize: isModeA ? '0.85rem' : '1.05rem', fontWeight: 500 }}>{opt.label}</span>
                    </button>
                  );
                })}
                <button
                  type="button"
                  aria-pressed={st.passed}
                  aria-label="이대로 좋아요"
                  onClick={() => handlePassClick(ch)}
                  style={{
                    minHeight: isModeA ? '72px' : '56px',
                    padding: '0.7rem 1rem',
                    borderRadius: 999,
                    fontSize: isModeA ? '0.95rem' : '1.05rem',
                    fontWeight: 700,
                    cursor: 'pointer',
                    border: 'none',
                    background: st.passed ? '#7ec8e3' : '#f4f4f4',
                    color: st.passed ? '#fff' : '#444',
                  }}
                >
                  ✅ 이대로 좋아요
                </button>
              </div>

              <div style={{ display: 'flex', gap: '0.5rem', marginBottom: '0.5rem' }}>
                <button
                  type="button"
                  className={recordingIndex === ch.index ? 'pulse' : ''}
                  aria-label={recordingIndex === ch.index ? '녹음 멈추기' : '말하기'}
                  onClick={() => handleRecordClick(ch)}
                  style={{
                    padding: '0.4rem 0.75rem',
                    borderRadius: 999,
                    background: recordingIndex === ch.index ? '#ff8a7a' : '#fff',
                    color: recordingIndex === ch.index ? '#fff' : '#444',
                    border: '2px solid #e5e5e5',
                    fontSize: '0.9rem',
                    cursor: 'pointer',
                    fontWeight: 500,
                  }}
                >
                  {recordingIndex === ch.index ? '⏹ 그만' : '🎤 말하기'}
                </button>
                <button
                  type="button"
                  aria-label="쓰기"
                  onClick={() => patchState(ch.index, { writeOpen: !st.writeOpen })}
                  style={{
                    padding: '0.4rem 0.75rem',
                    borderRadius: 999,
                    background: '#fff',
                    color: '#444',
                    border: '2px solid #e5e5e5',
                    fontSize: '0.9rem',
                    cursor: 'pointer',
                    fontWeight: 500,
                  }}
                >
                  ⌨️ 쓰기
                </button>
              </div>

              {voiceNotices[ch.index] && (
                <p style={{ fontSize: '0.9rem', color: '#888', margin: '0.25rem 0' }}>{voiceNotices[ch.index]}</p>
              )}

              {st.writeOpen && (
                <div style={{ marginTop: '0.5rem' }}>
                  {!isModeA && (
                    <p style={{ fontSize: '0.85rem', color: '#888', margin: '0 0 0.5rem' }}>누가 쓰나요?</p>
                  )}
                  <div style={{ display: 'flex', gap: '0.5rem', marginBottom: '0.5rem' }}>
                    <button
                      type="button"
                      aria-pressed={st.by === 'child'}
                      onClick={() => patchState(ch.index, { by: 'child' })}
                      style={{
                        padding: '0.4rem 0.75rem',
                        borderRadius: 999,
                        background: st.by === 'child' ? '#7ec8e3' : '#f4f4f4',
                        color: st.by === 'child' ? '#fff' : '#444',
                        border: 'none',
                        fontSize: '0.9rem',
                        cursor: 'pointer',
                        fontWeight: 500,
                      }}
                    >
                      아이가 직접
                    </button>
                    <button
                      type="button"
                      aria-pressed={st.by === 'parent'}
                      onClick={() => patchState(ch.index, { by: 'parent' })}
                      style={{
                        padding: '0.4rem 0.75rem',
                        borderRadius: 999,
                        background: st.by === 'parent' ? '#7ec8e3' : '#f4f4f4',
                        color: st.by === 'parent' ? '#fff' : '#444',
                        border: 'none',
                        fontSize: '0.9rem',
                        cursor: 'pointer',
                        fontWeight: 500,
                      }}
                    >
                      부모가 대신
                    </button>
                  </div>

                  <textarea
                    value={st.text}
                    onChange={(e) => patchState(ch.index, { text: e.target.value })}
                    maxLength={200}
                    rows={3}
                    placeholder="예: 토토가 당근을 좋아했으면 좋겠어"
                    aria-label={`${ch.title} 개입 내용`}
                    style={{
                      width: '100%',
                      borderRadius: '0.75rem',
                      border: '2px solid #e5e5e5',
                      padding: '0.6rem',
                      fontSize: '1rem',
                      fontFamily: 'inherit',
                      boxSizing: 'border-box',
                      resize: 'vertical',
                    }}
                  />
                  <p style={{ fontSize: '0.8rem', color: '#888', textAlign: 'right', margin: '0.25rem 0 0' }}>
                    {st.text.length} / 200
                  </p>
                </div>
              )}
            </div>
          );
        })}
      </div>

      <div
        style={{
          position: 'fixed',
          left: 0,
          right: 0,
          bottom: 0,
          background: '#fff',
          borderTop: '2px solid #eee',
          padding: '1rem',
          zIndex: 20,
          display: 'flex',
          flexDirection: 'column',
          gap: '0.6rem',
          alignItems: 'center',
        }}
      >
        {!showConfirmPanel ? (
          <button type="button" className="btn btn-big btn-coral" onClick={() => setShowConfirmPanel(true)}>
            <span className="btn-emoji">✨</span>
            <span>이야기 만들기 시작!</span>
          </button>
        ) : (
          // 의도 확인은 여기 1회만 (window.confirm 사용 금지)
          <div role="dialog" aria-live="polite" style={{ width: '100%', textAlign: 'center' }}>
            <p style={{ margin: '0 0 0.5rem', fontSize: '1.1rem', fontWeight: 700 }}>이렇게 만들까요?</p>
            <ul
              style={{
                listStyle: 'none',
                padding: 0,
                margin: '0 0 0.75rem',
                display: 'flex',
                flexDirection: 'column',
                gap: '0.25rem',
              }}
            >
              {summaryLines.map((line, i) => (
                <li key={i} style={{ fontSize: '0.95rem', color: '#555' }}>
                  {line}
                </li>
              ))}
              {extraCount > 0 && <li style={{ fontSize: '0.9rem', color: '#888' }}>외 {extraCount}개</li>}
            </ul>
            <div style={{ display: 'flex', gap: '0.6rem', justifyContent: 'center', flexWrap: 'wrap' }}>
              <button type="button" className="btn btn-big btn-coral" onClick={handleSubmit} disabled={submitting}>
                <span className="btn-emoji">👍</span>
                <span>{submitting ? '보내는 중…' : '좋아요'}</span>
              </button>
              <button
                type="button"
                className="btn btn-sky"
                onClick={() => setShowConfirmPanel(false)}
                disabled={submitting}
              >
                <span className="btn-emoji">🔄</span>
                <span>다시 고를래요</span>
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
