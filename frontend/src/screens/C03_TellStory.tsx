import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ApiError, createJob, uploadStoryText, uploadTextFile, uploadVoice, uploadVoiceFile } from '../lib/api';
import { useApp } from '../lib/store';

function messageFor(e: unknown): string {
  const status = e instanceof ApiError ? e.status : 0;
  if (status === 409) return '이 이야기는 이미 책에 담겨 있어요. 다른 이야기를 들려줄래요? 🌈';
  if (status === 413 || status === 422) return '앗, 이야기가 잘 전해지지 않았어요. 조금 짧게 다시 해볼까요? 🌱';
  return '앗, 이야기가 잘 안 올라갔어요. 다시 한 번 해볼까요? 🌱';
}

// 아래 상수는 backend/app/services/media.py 값과 반드시 일치시킬 것
const MAX_AUDIO_BYTES = 20 * 1024 * 1024;
const MAX_AUDIO_SECONDS = 180;
const ALLOWED_AUDIO_EXTS = ['mp3', 'm4a', 'wav', 'webm', 'mp4', 'mpga', 'mpeg'];
const UNSUPPORTED_AUDIO_EXTS = ['aac', 'ogg'];
const MAX_TEXT_BYTES = 1 * 1024 * 1024;
const ALLOWED_TEXT_EXTS = ['txt', 'md'];
const TEXT_PREVIEW_CHARS = 200;

function extOf(name: string): string {
  const idx = name.lastIndexOf('.');
  return idx >= 0 ? name.slice(idx + 1).toLowerCase() : '';
}

function formatBytes(n: number): string {
  if (n >= 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + 'MB';
  if (n >= 1024) return (n / 1024).toFixed(1) + 'KB';
  return n + 'B';
}

function messageForFile(e: unknown, kind: 'audio' | 'text'): string {
  const status = e instanceof ApiError ? e.status : 0;
  if (status === 415) return '이 파일은 아직 못 읽어요. 다른 파일로 해볼까요? 🌱';
  if (status === 413) return kind === 'audio' ? '이야기가 너무 길어요. 조금 짧은 소리로 해볼까요? 🌱' : '파일이 너무 커요. 조금 짧은 글로 해볼까요? 🌱';
  if (status === 422) return '파일에 글자가 없어요. 다시 골라볼까요? 🌱';
  if (status === 400) return '글자를 읽을 수 없어요. 다른 파일로 해볼까요? 🌱';
  if (status === 404) return '앗, 다시 해볼까요? 🌱';
  return messageFor(e);
}

export default function C03_TellStory() {
  const navigate = useNavigate();
  const { draft, updateDraft, ageMode } = useApp();

  const [tab, setTab] = useState<'voice' | 'text' | 'audioFile' | 'textFile'>('voice');
  // 🎵 소리 파일 탭
  const [audioFile, setAudioFile] = useState<File | null>(null);
  const [audioFileDuration, setAudioFileDuration] = useState<number | null>(null);
  const [audioFileNote, setAudioFileNote] = useState<string | null>(null);
  // 📄 글 파일 탭
  const [textFile, setTextFile] = useState<File | null>(null);
  const [textPreview, setTextPreview] = useState<string>('');
  const [textFileNote, setTextFileNote] = useState<string | null>(null);
  const [recording, setRecording] = useState(false);
  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [micError, setMicError] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [writtenBy, setWrittenBy] = useState<'child' | 'parent'>('parent');
  const [text, setText] = useState('');

  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const blobRef = useRef<Blob | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const recordStartRef = useRef<number>(0);
  const durationSecRef = useRef<number>(1);

  useEffect(() => {
    return () => {
      streamRef.current?.getTracks().forEach((t) => t.stop());
    };
  }, []);

  const startRecording = async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      chunksRef.current = [];
      const rec = new MediaRecorder(stream);
      rec.ondataavailable = (ev) => {
        if (ev.data.size > 0) chunksRef.current.push(ev.data);
      };
      rec.onstop = () => {
        durationSecRef.current = Math.max(1, Math.round((Date.now() - recordStartRef.current) / 1000));
        const blob = new Blob(chunksRef.current, { type: rec.mimeType || 'audio/webm' });
        blobRef.current = blob;
        setAudioUrl((prev) => {
          if (prev) URL.revokeObjectURL(prev);
          return URL.createObjectURL(blob);
        });
        stream.getTracks().forEach((t) => t.stop());
      };
      mediaRecorderRef.current = rec;
      recordStartRef.current = Date.now();
      rec.start();
      setRecording(true);
      setMicError(false);
    } catch {
      setMicError(true);
    }
  };

  const stopRecording = () => {
    mediaRecorderRef.current?.stop();
    setRecording(false);
  };

  const hasArtwork = Boolean(draft.projectId) && !draft.noArtwork;
  // 그림 보기/전에 그린 그림에서 넘어온 경우 — 그림 업로드 단계를 건너뛰었다는 안내를 보여준다
  const reused = Boolean(draft.reusedArtworks);

  const onSkipVoice = async () => {
    setBusy(true);
    setError(null);
    try {
      const pid = draft.projectId;
      if (!pid) {
        setError('앗, 이야기를 담을 곳을 못 찾았어요. 처음부터 다시 해볼까요? 🌱');
        setBusy(false);
        return;
      }
      const job = await createJob(pid);
      updateDraft({ jobId: job.id });
      navigate('/magic');
    } catch (e) {
      setBusy(false);
      setError(messageFor(e));
    }
  };

  const onComplete = async () => {
    if (!blobRef.current) return;
    setBusy(true);
    setError(null);
    updateDraft({ audioBlob: blobRef.current });
    try {
      const pid = draft.projectId;
      if (!pid) {
        setError('앗, 이야기를 담을 곳을 못 찾았어요. 처음부터 다시 해볼까요? 🌱');
        setBusy(false);
        return;
      }
      await uploadVoice(pid, blobRef.current, durationSecRef.current);
      const job = await createJob(pid);
      updateDraft({ jobId: job.id });
      navigate('/magic');
    } catch (e) {
      setBusy(false);
      setError(messageFor(e));
    }
  };

  const onSubmitText = async () => {
    const pid = draft.projectId;
    if (!pid) {
      setError('앗, 이야기를 담을 곳을 못 찾았어요. 처음부터 다시 해볼까요? 🌱');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await uploadStoryText(pid, text.trim(), writtenBy);
      const job = await createJob(pid);
      updateDraft({ jobId: job.id });
      navigate('/magic');
    } catch (e) {
      setBusy(false);
      setError(messageFor(e));
    }
  };

  // 🎵 소리 파일 선택 — 확장자·크기·길이를 서버 규칙과 동일하게 미리 걸러 준다
  const onPickAudioFile = (f: File | null) => {
    setAudioFile(null);
    setAudioFileDuration(null);
    setAudioFileNote(null);
    setError(null);
    if (!f) return;

    const ext = extOf(f.name);
    if (UNSUPPORTED_AUDIO_EXTS.includes(ext)) {
      setError('이 소리 파일은 아직 못 읽어요 — mp3, m4a, wav, webm 으로 바꿔서 올려 주세요 🌱');
      return;
    }
    if (!ALLOWED_AUDIO_EXTS.includes(ext)) {
      setError('이 파일은 아직 못 읽어요. 다른 파일로 해볼까요? 🌱');
      return;
    }
    if (f.size > MAX_AUDIO_BYTES) {
      setError('파일이 너무 커요. 조금 짧은 소리로 해볼까요? 🌱');
      return;
    }
    if (f.size === 0) {
      setError('파일이 비어 있어요. 다시 골라볼까요? 🌱');
      return;
    }

    setAudioFile(f);

    // 브라우저에서 길이 측정 시도 — 실패하면 duration_seconds 를 안 보내고 서버 추정에 맡긴다
    const url = URL.createObjectURL(f);
    const probe = new Audio();
    probe.onloadedmetadata = () => {
      const d = probe.duration;
      URL.revokeObjectURL(url);
      if (typeof d === 'number' && Number.isFinite(d) && d > 0) {
        if (d > MAX_AUDIO_SECONDS) {
          setError('이야기가 너무 길어요. 3분까지 올릴 수 있어요 🌱');
          setAudioFile(null);
        } else {
          setAudioFileDuration(Math.round(d));
        }
      }
    };
    probe.onerror = () => {
      URL.revokeObjectURL(url);
      setAudioFileDuration(null);
    };
    probe.src = url;
  };

  // 🎵 소리 파일 업로드
  const onSubmitAudioFile = async () => {
    if (!audioFile) return;
    const pid = draft.projectId;
    if (!pid) {
      setError('앗, 이야기를 담을 곳을 못 찾았어요. 처음부터 다시 해볼까요? 🌱');
      return;
    }
    setBusy(true);
    setError(null);
    setAudioFileNote(null);
    try {
      const notices: string[] = [];
      const res = await uploadVoiceFile(pid, audioFile, audioFileDuration ?? undefined);
      if (res.duration_estimated) {
        setAudioFileNote('길이는 대략으로 계산했어요');
        notices.push('소리 길이는 대략으로 계산했어요');
      }
      const job = await createJob(pid);
      updateDraft({ jobId: job.id, notices: notices.length ? notices : undefined });
      navigate('/magic');
    } catch (e) {
      setBusy(false);
      setError(messageForFile(e, 'audio'));
    }
  };

  // 📄 글 파일 선택
  const onPickTextFile = (f: File | null) => {
    setTextFile(null);
    setTextPreview('');
    setError(null);
    if (!f) return;

    const ext = extOf(f.name);
    if (!ALLOWED_TEXT_EXTS.includes(ext)) {
      setError('이 파일은 아직 못 읽어요. txt 나 md 파일로 해볼까요? 🌱');
      return;
    }
    if (f.size > MAX_TEXT_BYTES) {
      setError('파일이 너무 커요. 조금 짧은 글로 해볼까요? 🌱');
      return;
    }
    if (f.size === 0) {
      setError('파일이 비어 있어요. 다시 골라볼까요? 🌱');
      return;
    }

    setTextFile(f);

    // 미리보기는 참고용 — 인코딩이 깨져 실패해도 업로드는 그대로 진행한다(서버가 cp949 재시도)
    try {
      const reader = new FileReader();
      reader.onload = () => {
        setTextPreview(String(reader.result ?? '').slice(0, TEXT_PREVIEW_CHARS));
      };
      reader.onerror = () => {
        setTextPreview('');
      };
      reader.readAsText(f);
    } catch {
      // 조용히 무시
    }
  };

  // 📄 글 파일 업로드
  const onSubmitTextFile = async () => {
    if (!textFile) return;
    const pid = draft.projectId;
    if (!pid) {
      setError('앗, 이야기를 담을 곳을 못 찾았어요. 처음부터 다시 해볼까요? 🌱');
      return;
    }
    setBusy(true);
    setError(null);
    setTextFileNote(null);
    try {
      const notices: string[] = [];
      const res = await uploadTextFile(pid, textFile, writtenBy);
      if (res.truncated === true) {
        setTextFileNote('글이 길어서 앞부분만 담았어요');
        notices.push('글이 길어서 앞부분만 담았어요');
      }
      const job = await createJob(pid);
      updateDraft({ jobId: job.id, notices: notices.length ? notices : undefined });
      navigate('/magic');
    } catch (e) {
      setBusy(false);
      setError(messageForFile(e, 'text'));
    }
  };

  const modeA = ageMode === 'A';

  return (
    <div className="screen">
      <div className="top-bar">
        <button className="btn btn-back" onClick={() => navigate(-1)} aria-label="뒤로">⬅️</button>
      </div>
      <div className="screen-center fade-in">
        <div
          role="tablist"
          aria-label="이야기 입력 방식"
        >
          <div style={{ display: 'flex', gap: '0.5rem', justifyContent: 'center', flexWrap: 'wrap' }}>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'voice'}
              disabled={recording || busy}
              onClick={() => setTab('voice')}
              style={{
                padding: '0.6rem 1.1rem',
                borderRadius: 999,
                border: 'none',
                cursor: 'pointer',
                fontSize: '1.05rem',
                fontWeight: 700,
                minHeight: 44,
                background: tab === 'voice' ? '#ff8a7a' : '#f0f0f0',
                color: tab === 'voice' ? '#fff' : '#555',
              }}
            >
              🎤 말하기
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'text'}
              disabled={recording || busy}
              onClick={() => setTab('text')}
              style={{
                padding: '0.6rem 1.1rem',
                borderRadius: 999,
                border: 'none',
                cursor: 'pointer',
                fontSize: '1.05rem',
                fontWeight: 700,
                minHeight: 44,
                background: tab === 'text' ? '#ff8a7a' : '#f0f0f0',
                color: tab === 'text' ? '#fff' : '#555',
              }}
            >
              ⌨️ 쓰기
            </button>
            {!modeA && (
              <button
                type="button"
                role="tab"
                aria-selected={tab === 'audioFile'}
                disabled={recording || busy}
                onClick={() => setTab('audioFile')}
                style={{
                  padding: '0.6rem 1.1rem',
                  borderRadius: 999,
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: '1.05rem',
                  fontWeight: 700,
                  minHeight: 44,
                  background: tab === 'audioFile' ? '#ff8a7a' : '#f0f0f0',
                  color: tab === 'audioFile' ? '#fff' : '#555',
                }}
              >
                🎵 소리 파일
              </button>
            )}
            {!modeA && (
              <button
                type="button"
                role="tab"
                aria-selected={tab === 'textFile'}
                disabled={recording || busy}
                onClick={() => setTab('textFile')}
                style={{
                  padding: '0.6rem 1.1rem',
                  borderRadius: 999,
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: '1.05rem',
                  fontWeight: 700,
                  minHeight: 44,
                  background: tab === 'textFile' ? '#ff8a7a' : '#f0f0f0',
                  color: tab === 'textFile' ? '#fff' : '#555',
                }}
              >
                📄 글 파일
              </button>
            )}
          </div>
          {modeA && (
            /* 모드 A(3~5세)에서 파일 첨부는 주로 부모가 쓰는 기능이라 작게 하단에 배치한다 */
            <div style={{ display: 'flex', gap: '0.4rem', justifyContent: 'center', marginTop: '0.5rem', opacity: 0.85 }}>
              <button
                type="button"
                role="tab"
                aria-selected={tab === 'audioFile'}
                disabled={recording || busy}
                onClick={() => setTab('audioFile')}
                style={{
                  padding: '0.35rem 0.7rem',
                  borderRadius: 999,
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: '0.8rem',
                  fontWeight: 700,
                  minHeight: 44,
                  background: tab === 'audioFile' ? '#ff8a7a' : '#f0f0f0',
                  color: tab === 'audioFile' ? '#fff' : '#555',
                }}
              >
                🎵 소리 파일
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={tab === 'textFile'}
                disabled={recording || busy}
                onClick={() => setTab('textFile')}
                style={{
                  padding: '0.35rem 0.7rem',
                  borderRadius: 999,
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: '0.8rem',
                  fontWeight: 700,
                  minHeight: 44,
                  background: tab === 'textFile' ? '#ff8a7a' : '#f0f0f0',
                  color: tab === 'textFile' ? '#fff' : '#555',
                }}
              >
                📄 글 파일
              </button>
            </div>
          )}
        </div>

        {reused && (
          <div
            style={{
              background: '#f2fbff',
              border: '2px solid #bfe8ff',
              borderRadius: '1rem',
              padding: '0.8rem 1rem',
              margin: '0.5rem 0',
              textAlign: 'center',
              fontSize: '1.05rem',
              color: '#33607a',
            }}
          >
            🎨 그림은 준비됐어요! 이야기를 들려줄까요?
          </div>
        )}
        {error && (
          <div role="alert" style={{ background: '#fff4f2', border: '2px solid #ffc9bf', borderRadius: '1rem', padding: '0.9rem 1rem', margin: '0.5rem 0', textAlign: 'center' }}>
            <p style={{ margin: '0 0 0.6rem', fontSize: '1.05rem' }}>{error}</p>
            <button type="button" className="btn btn-sky" onClick={() => setError(null)}>
              <span className="btn-emoji">🔄</span><span>다시 시도</span>
            </button>
          </div>
        )}

        {tab === 'voice' && (
          <>
            {!recording && !audioUrl && (
              <>
                {!modeA && <p className="title">그림 이야기를 들려줘!</p>}
                <button className="btn btn-round-xl btn-coral" aria-label="녹음 시작" onClick={startRecording}>🎤</button>
                {micError && <p className="subtitle">마이크가 부끄러운가 봐요. 다시 눌러볼까요? 🎈</p>}
                {hasArtwork && (
                  <button className="btn btn-sky" onClick={onSkipVoice} disabled={busy} aria-label="이야기 없이 그림만으로 만들기">
                    <span className="btn-emoji">✨</span>
                    {!modeA && <span>이야기는 다음에, 그림만으로 만들어줘</span>}
                  </button>
                )}
              </>
            )}

            {recording && (
              <>
                <button className="btn btn-round-xl btn-coral pulse" aria-label="녹음 끝내기" onClick={stopRecording}>🎤</button>
                {modeA ? <p className="subtitle">👂✨</p> : <p className="subtitle">듣고 있어요… 다 말하면 눌러 주세요!</p>}
              </>
            )}

            {audioUrl && !recording && (
              <>
                <audio src={audioUrl} controls style={{ width: '100%' }} />
                <button className="btn btn-big btn-coral" onClick={onComplete} disabled={busy}>
                  <span className="btn-emoji">✨</span>
                  <span>{busy ? '보내는 중…' : '다 했어!'}</span>
                </button>
                <button className="btn btn-sky" onClick={startRecording} aria-label="다시 말하기">
                  <span className="btn-emoji">🔄</span>
                  {!modeA && <span>다시 말하기</span>}
                </button>
              </>
            )}
          </>
        )}

        {tab === 'text' && (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '0.75rem', width: '100%' }}>
            {!modeA && <p className="title">이야기를 써 볼까요?</p>}
            <div role="group" aria-label="누가 쓰나요" style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
              <span style={{ fontSize: '0.95rem', color: '#666' }}>누가 쓰나요?</span>
              <button
                type="button"
                onClick={() => setWrittenBy('child')}
                style={{
                  padding: '0.4rem 0.9rem',
                  borderRadius: 999,
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: '0.95rem',
                  fontWeight: 700,
                  background: writtenBy === 'child' ? '#7ec8e3' : '#f0f0f0',
                  color: writtenBy === 'child' ? '#fff' : '#555',
                }}
              >
                아이가 직접
              </button>
              <button
                type="button"
                onClick={() => setWrittenBy('parent')}
                style={{
                  padding: '0.4rem 0.9rem',
                  borderRadius: 999,
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: '0.95rem',
                  fontWeight: 700,
                  background: writtenBy === 'parent' ? '#7ec8e3' : '#f0f0f0',
                  color: writtenBy === 'parent' ? '#fff' : '#555',
                }}
              >
                부모가 대신
              </button>
            </div>
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              maxLength={2000}
              rows={8}
              placeholder="여기에 이야기를 써 주세요. 예: 용이 하늘을 날았어요!"
              aria-label="이야기 텍스트"
              style={{
                width: '100%',
                minHeight: '11rem',
                fontSize: '1.1rem',
                lineHeight: 1.6,
                padding: '0.9rem',
                borderRadius: '1rem',
                border: '2px solid #e5e5e5',
                resize: 'vertical',
                fontFamily: 'inherit',
                boxSizing: 'border-box',
              }}
            />
            <p style={{ fontSize: '0.85rem', color: text.length > 2000 ? '#e5484d' : '#888', alignSelf: 'flex-end', margin: '0.25rem 0' }}>
              {text.length} / 2000
            </p>
            <button
              className="btn btn-big btn-coral"
              onClick={onSubmitText}
              disabled={busy || text.trim().length === 0 || text.length > 2000}
            >
              <span className="btn-emoji">✨</span>
              <span>{busy ? '보내는 중…' : '다 썼어!'}</span>
            </button>
          </div>
        )}

        {tab === 'audioFile' && (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '0.75rem', width: '100%' }}>
            {!modeA && <p className="title">소리 파일을 골라 주세요</p>}
            <input
              type="file"
              accept="audio/*,.mp3,.m4a,.wav,.webm,.mp4"
              aria-label="소리 파일 선택"
              disabled={busy}
              onChange={(e) => onPickAudioFile(e.target.files?.[0] ?? null)}
              style={{ fontSize: '1rem' }}
            />
            {audioFile && (
              <p style={{ fontSize: '0.95rem', color: '#555', wordBreak: 'break-all' }}>
                {audioFile.name} ({formatBytes(audioFile.size)})
              </p>
            )}
            {audioFile && audioFileDuration !== null && (
              <p style={{ fontSize: '0.85rem', color: '#888' }}>약 {audioFileDuration}초</p>
            )}
            {audioFileNote && <p style={{ fontSize: '0.8rem', color: '#888' }}>{audioFileNote}</p>}
            {!modeA && <p style={{ fontSize: '0.8rem', color: '#999' }}>mp3, m4a, wav, webm 파일을 3분까지 올릴 수 있어요</p>}
            <button
              className="btn btn-big btn-coral"
              onClick={onSubmitAudioFile}
              disabled={busy || !audioFile}
            >
              <span className="btn-emoji">✨</span>
              <span>{busy ? '보내는 중…' : '이 소리로 만들래!'}</span>
            </button>
          </div>
        )}

        {tab === 'textFile' && (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '0.75rem', width: '100%' }}>
            {!modeA && <p className="title">글 파일을 골라 주세요</p>}
            <div role="group" aria-label="누가 썼나요" style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
              <span style={{ fontSize: '0.95rem', color: '#666' }}>누가 썼나요?</span>
              <button
                type="button"
                onClick={() => setWrittenBy('child')}
                style={{
                  padding: '0.4rem 0.9rem',
                  borderRadius: 999,
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: '0.95rem',
                  fontWeight: 700,
                  background: writtenBy === 'child' ? '#7ec8e3' : '#f0f0f0',
                  color: writtenBy === 'child' ? '#fff' : '#555',
                }}
              >
                아이가 직접
              </button>
              <button
                type="button"
                onClick={() => setWrittenBy('parent')}
                style={{
                  padding: '0.4rem 0.9rem',
                  borderRadius: 999,
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: '0.95rem',
                  fontWeight: 700,
                  background: writtenBy === 'parent' ? '#7ec8e3' : '#f0f0f0',
                  color: writtenBy === 'parent' ? '#fff' : '#555',
                }}
              >
                부모가 대신
              </button>
            </div>
            <input
              type="file"
              accept=".txt,.md,text/plain,text/markdown"
              aria-label="글 파일 선택"
              disabled={busy}
              onChange={(e) => onPickTextFile(e.target.files?.[0] ?? null)}
              style={{ fontSize: '1rem' }}
            />
            {textFile && (
              <p style={{ fontSize: '0.95rem', color: '#555', wordBreak: 'break-all' }}>
                {textFile.name} ({formatBytes(textFile.size)})
              </p>
            )}
            {textPreview && (
              <>
                <p style={{ fontSize: '0.8rem', color: '#888', alignSelf: 'flex-start', margin: 0 }}>미리보기</p>
                <pre style={{ width: '100%', maxHeight: '8rem', overflow: 'auto', background: '#faf8f5', border: '1px solid #eee', borderRadius: '0.75rem', padding: '0.75rem', fontSize: '0.85rem', lineHeight: 1.5, whiteSpace: 'pre-wrap', wordBreak: 'break-word', margin: 0, fontFamily: 'inherit', boxSizing: 'border-box' }}>{textPreview}</pre>
              </>
            )}
            {textFileNote && <p style={{ fontSize: '0.8rem', color: '#888' }}>{textFileNote}</p>}
            {!modeA && <p style={{ fontSize: '0.8rem', color: '#999' }}>txt, md 파일을 올릴 수 있어요</p>}
            <button
              className="btn btn-big btn-coral"
              onClick={onSubmitTextFile}
              disabled={busy || !textFile}
            >
              <span className="btn-emoji">✨</span>
              <span>{busy ? '보내는 중…' : '이 글로 만들래!'}</span>
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
