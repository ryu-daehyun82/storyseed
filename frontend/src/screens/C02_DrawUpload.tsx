import { useState, useRef, useEffect, useCallback } from 'react';
import type { ChangeEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { ApiError, createProject, uploadArtworks, listReusableCharacters } from '../lib/api';
import type { ReusableCharacter, ArtworkMode } from '../lib/api';
import { useApp } from '../lib/store';
import { ARTWORK_MODE_OPTIONS, getDefaultArtworkMode } from '../lib/artworkMode';
import { LESSON_OPTIONS, MAX_LESSON_TAGS, getDefaultLessonTags, toLessonPayload } from '../lib/lessons';
import { PAGE_COUNT_OPTIONS, getDefaultPageCount, setDefaultPageCount, pageCountNotice } from '../lib/pageCount';
import type { PageCount } from '../lib/pageCount';

const MAX_ARTWORKS = 6;

function uploadMessage(e: unknown): string {
  const status = e instanceof ApiError ? e.status : 0;
  if (status === 400) return '그림을 담지 못했어요. 6장까지만 올릴 수 있어요 🌱';
  if (status === 409) return '이 그림은 이미 이 책에 있어요. 다른 그림을 보여줄래요? 🌈';
  if (status === 413) return '그림이 너무 커서 못 올렸어요. 조금 작은 그림으로 해볼까요? 🌱';
  if (status === 415 || status === 422) return '앗, 이 그림은 읽기 어려웠어요. 다른 그림으로 해볼까요? 🌱';
  return '앗, 그림이 잘 안 올라갔어요. 다시 한 번 해볼까요? 🌱';
}

function kindEmoji(kind: string | null): string {
  if (!kind) return '🐾';
  if (kind.includes('사람') || kind.includes('person')) return '🧒';
  if (kind.includes('동물') || kind.includes('animal')) return '🐻';
  return '✨';
}

export default function C02_DrawUpload() {
  const { currentChild, ageMode, updateDraft } = useApp();
  const navigate = useNavigate();

  const fileRef = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [previews, setPreviews] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [partialNotice, setPartialNotice] = useState<string | null>(null);
  const [characters, setCharacters] = useState<ReusableCharacter[]>([]);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [artworkMode, setArtworkMode] = useState<ArtworkMode>(() => getDefaultArtworkMode());
  const [lessonTags, setLessonTags] = useState<string[]>(() => getDefaultLessonTags());
  const [targetPageCount, setTargetPageCount] = useState<PageCount>(() => getDefaultPageCount());
  const handedOff = useRef(false);
  const previewsRef = useRef<string[]>([]);
  previewsRef.current = previews;

  // TODO: Capacitor Camera plugin for native camera (currently browser file input; add capture attr if needed)

  useEffect(() => {
    if (!currentChild) return;
    listReusableCharacters(currentChild.id)
      .then(setCharacters)
      .catch(() => { /* 캐릭터 재사용은 선택 기능 — 실패해도 조용히 무시 */ });
  }, [currentChild]);

  const onFile = (e: ChangeEvent<HTMLInputElement>) => {
    const selected = Array.from(e.target.files ?? []);
    if (selected.length === 0) return;
    const remaining = MAX_ARTWORKS - files.length;
    if (remaining <= 0) {
      setError('그림은 6장까지 올릴 수 있어요 🌱');
      return;
    }
    const toAdd = selected.slice(0, remaining);
    if (selected.length > remaining) {
      setError('그림은 6장까지 올릴 수 있어요 🌱');
    }
    setFiles((prev) => [...prev, ...toAdd]);
    setPreviews((prev) => [...prev, ...toAdd.map((f) => URL.createObjectURL(f))]);
    e.target.value = '';
  };

  const removeImage = useCallback((index: number) => {
    setFiles((prev) => prev.filter((_, i) => i !== index));
    setPreviews((prev) => {
      URL.revokeObjectURL(prev[index]);
      return prev.filter((_, i) => i !== index);
    });
  }, []);

  useEffect(() => {
    return () => {
      if (!handedOff.current) {
        previewsRef.current.forEach((url) => URL.revokeObjectURL(url));
      }
    };
  }, []);

  const toggleCharacter = (id: string) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const onDone = async () => {
    if (!currentChild || files.length === 0) return;
    setBusy(true);
    setError(null);
    setPartialNotice(null);
    try {
      // TODO(character-reuse): 백엔드 options 반영 필요 — 현재 백엔드는 character_ids를 무시함(UI는 정상 동작)
      const project = await createProject(
        currentChild.id,
        undefined,
        { artwork_mode: artworkMode, target_page_count: targetPageCount, ...(selectedIds.length > 0 ? { character_ids: selectedIds } : {}), ...(toLessonPayload(lessonTags) ? { lesson: toLessonPayload(lessonTags) } : {}) }
      );
      const result = await uploadArtworks(project.id, files);
      handedOff.current = true;
      updateDraft({
        projectId: project.id,
        imageUrl: previews[0],
        noArtwork: false,
        characterIds: selectedIds,
        targetPageCount,
      });
      if (result.length < files.length) {
        setPartialNotice(`그림 ${files.length}장 중 ${result.length}장이 담겼어요 🌱`);
      }
      navigate('/tell');
    } catch (e) {
      setBusy(false);
      setError(uploadMessage(e));
    }
  };

  const onSkipArtwork = async () => {
    if (!currentChild) return;
    setBusy(true);
    setError(null);
    try {
      // TODO(character-reuse): 백엔드 options 반영 필요 — 현재 백엔드는 character_ids를 무시함(UI는 정상 동작)
      const project = await createProject(
        currentChild.id,
        undefined,
        { artwork_mode: artworkMode, target_page_count: targetPageCount, ...(selectedIds.length > 0 ? { character_ids: selectedIds } : {}), ...(toLessonPayload(lessonTags) ? { lesson: toLessonPayload(lessonTags) } : {}) }
      );
      updateDraft({
        projectId: project.id,
        imageUrl: undefined,
        noArtwork: true,
        characterIds: selectedIds,
        targetPageCount,
      });
      navigate('/tell');
    } catch (e) {
      setBusy(false);
      setError(uploadMessage(e));
    }
  };

  const isModeB = ageMode === 'B';
  const atMax = files.length >= MAX_ARTWORKS;

  return (
    <div className="screen">
      <div className="top-bar">
        <button className="btn btn-back" aria-label="뒤로" onClick={() => navigate(-1)}>
          ⬅️
        </button>
      </div>
      <div className="screen-center fade-in">
        {(error || partialNotice) && (
          <div role="alert" style={{ background: '#fff4f2', border: '2px solid #ffc9bf', borderRadius: '1rem', padding: '0.9rem 1rem', marginBottom: '0.75rem', textAlign: 'center' }}>
            <p style={{ margin: '0 0 0.6rem', fontSize: '1.05rem' }}>{error ?? partialNotice}</p>
            <button type="button" className="btn btn-sky" onClick={() => { setError(null); setPartialNotice(null); }}>
              <span className="btn-emoji">🔄</span>
              <span>다시 시도</span>
            </button>
          </div>
        )}
        {characters.length > 0 && (
          <div style={{ marginBottom: '1.25rem' }}>
            <p className="subtitle">누구 이야기로 만들까? (안 골라도 괜찮아요)</p>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem', justifyContent: 'center' }}>
              {characters.map((char) => {
                const selected = selectedIds.includes(char.id);
                return (
                  <button
                    key={char.id}
                    type="button"
                    aria-pressed={selected}
                    onClick={() => toggleCharacter(char.id)}
                    style={{
                      borderRadius: '999px',
                      padding: '0.45rem 0.95rem',
                      fontWeight: 700,
                      cursor: 'pointer',
                      border: 'none',
                      background: selected ? '#7ec8e3' : '#f0f0f0',
                      color: selected ? '#fff' : '#555',
                    }}
                  >
                    {kindEmoji(char.kind)} {char.name}
                  </button>
                );
              })}
            </div>
          </div>
        )}
        {files.length === 0 ? (
          <>
            <div style={{ fontSize: '4rem', marginBottom: '1rem' }} aria-hidden="true">
              🎨
            </div>
            {isModeB && <p className="title">그림을 보여줘!</p>}
            <button
              className="btn btn-big btn-peach"
              onClick={() => fileRef.current?.click()}
              aria-label="그림 올리기"
            >
              <span className="btn-emoji">📷</span>
              {isModeB && <span>그림 올리기</span>}
            </button>
            <button
              className="btn btn-sky"
              onClick={onSkipArtwork}
              disabled={busy}
              aria-label="그림 없이 이야기만 할래"
            >
              <span className="btn-emoji">🎤</span>
              <span>그림 없이 이야기만 할래</span>
            </button>
            <button
              type="button"
              onClick={() => navigate('/reuse')}
              aria-label="전에 그린 그림 쓰기"
              style={{
                marginTop: '0.75rem',
                minHeight: 44,
                background: 'none',
                border: 'none',
                color: '#4A90D9',
                fontSize: '1rem',
                fontWeight: 700,
                textDecoration: 'underline',
                cursor: 'pointer',
              }}
            >
              📁 전에 그린 그림 쓰기
            </button>
          </>
        ) : (
          <>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem', justifyContent: 'center', marginBottom: '0.5rem' }}>
              {previews.map((url, idx) => (
                <div key={url} style={{ position: 'relative', width: '92px', height: '92px' }}>
                  <img
                    src={url}
                    alt={`그림 ${idx + 1}`}
                    style={{ width: '100%', height: '100%', objectFit: 'cover', borderRadius: '0.5rem' }}
                  />
                  <button
                    type="button"
                    aria-label={`${idx + 1}번째 그림 지우기`}
                    onClick={() => removeImage(idx)}
                    style={{
                      position: 'absolute',
                      top: '4px',
                      right: '4px',
                      minWidth: '28px',
                      minHeight: '28px',
                      borderRadius: '50%',
                      border: 'none',
                      background: 'rgba(0,0,0,0.6)',
                      color: '#fff',
                      cursor: 'pointer',
                      fontSize: '1rem',
                      lineHeight: 1,
                    }}
                  >
                    ×
                  </button>
                </div>
              ))}
            </div>
            <p style={{ fontSize: '0.95rem', color: '#666', textAlign: 'center', margin: '0.5rem 0' }}>
              그림을 여러 장 올리면 모두 한 이야기에 나와요 📖
            </p>
            <p style={{ fontSize: '0.95rem', color: '#666', textAlign: 'center', margin: '0.75rem 0 0.35rem' }}>
              그림은 어떻게 할까? 🎨
            </p>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem', justifyContent: 'center' }}>
              {ARTWORK_MODE_OPTIONS.map((opt) => (
                <button
                  type="button"
                  key={opt.value}
                  aria-pressed={artworkMode === opt.value}
                  onClick={() => setArtworkMode(opt.value)}
                  style={{
                    borderRadius: '999px',
                    padding: '0.45rem 0.95rem',
                    fontWeight: 700,
                    cursor: 'pointer',
                    border: 'none',
                    background: artworkMode === opt.value ? '#7ec8e3' : '#f0f0f0',
                    color: artworkMode === opt.value ? '#fff' : '#555',
                  }}
                >
                  {opt.emoji} {opt.label}
                </button>
              ))}
            </div>
            <p style={{ fontSize: '0.85rem', color: '#888', textAlign: 'center', margin: '0.35rem 0 0' }}>
              {ARTWORK_MODE_OPTIONS.find((o) => o.value === artworkMode)?.hint ?? ''}
            </p>
            <p style={{ fontSize: '0.95rem', color: '#666', textAlign: 'center', margin: '0.75rem 0 0.35rem' }}>
              책은 얼마나 길게 만들까? 📖
            </p>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem', justifyContent: 'center' }}>
              {PAGE_COUNT_OPTIONS.map((opt) => (
                <button
                  type="button"
                  key={opt.value}
                  aria-pressed={targetPageCount === opt.value}
                  onClick={() => {
                    setTargetPageCount(opt.value);
                    setDefaultPageCount(opt.value);
                  }}
                  style={{
                    borderRadius: '999px',
                    padding: '0.55rem 1rem',
                    minHeight: '44px',
                    fontSize: '1rem',
                    fontWeight: 700,
                    cursor: 'pointer',
                    border: 'none',
                    background: targetPageCount === opt.value ? '#b5e48c' : '#f0f0f0',
                    color: targetPageCount === opt.value ? '#fff' : '#555',
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                    gap: '0.1rem',
                  }}
                >
                  {opt.emoji} {opt.label}
                  <span style={{ fontSize: '0.8rem', opacity: 0.85 }}>{opt.value}쪽</span>
                </button>
              ))}
            </div>
            <p style={{ fontSize: '0.85rem', color: '#888', textAlign: 'center', margin: '0.35rem 0 0' }}>
              {PAGE_COUNT_OPTIONS.find((o) => o.value === targetPageCount)?.hint ?? ''}
            </p>
            {pageCountNotice(targetPageCount) && (
              <p style={{ fontSize: '0.85rem', color: '#c76a00', textAlign: 'center', margin: '0.2rem 0 0' }}>
                {pageCountNotice(targetPageCount)}
              </p>
            )}
            <p style={{ fontSize: '0.95rem', color: '#666', textAlign: 'center', margin: '1rem 0 0.35rem' }}>
              이번 이야기에 담고 싶은 것 (안 골라도 괜찮아요) 💛
            </p>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem', justifyContent: 'center' }}>
              {LESSON_OPTIONS.map((opt) => (
                <button
                  type="button"
                  key={opt.value}
                  aria-pressed={lessonTags.includes(opt.value)}
                  disabled={!lessonTags.includes(opt.value) && lessonTags.length >= MAX_LESSON_TAGS}
                  onClick={() =>
                    setLessonTags((prev) =>
                      prev.includes(opt.value)
                        ? prev.filter((t) => t !== opt.value)
                        : prev.length >= MAX_LESSON_TAGS
                          ? prev
                          : [...prev, opt.value]
                    )
                  }
                  style={{
                    borderRadius: '999px',
                    padding: '0.55rem 1rem',
                    minHeight: '44px',
                    fontSize: '1rem',
                    fontWeight: 700,
                    cursor: 'pointer',
                    border: 'none',
                    background: lessonTags.includes(opt.value) ? '#ffb4a2' : '#f0f0f0',
                    color: lessonTags.includes(opt.value) ? '#fff' : '#555',
                    opacity: !lessonTags.includes(opt.value) && lessonTags.length >= MAX_LESSON_TAGS ? 0.45 : 1,
                  }}
                >
                  {opt.emoji} {opt.value}
                </button>
              ))}
            </div>
            <p style={{ fontSize: '0.85rem', color: '#888', textAlign: 'center', margin: '0.35rem 0 0' }}>
              {lessonTags.length < MAX_LESSON_TAGS ? '3개까지 고를 수 있어요' : '3개 다 골랐어요! 🎉'}
            </p>
            <div style={{ display: 'flex', flexDirection: 'column', gap: '1rem', alignItems: 'center' }}>
              <button
                className="btn btn-big btn-coral"
                onClick={onDone}
                disabled={busy}
              >
                <span className="btn-emoji">✅</span>
                <span>{busy ? '보내는 중…' : (isModeB ? '다 그렸어!' : '완성!')}</span>
              </button>
              {!atMax ? (
                <button
                  className="btn btn-sky"
                  onClick={() => fileRef.current?.click()}
                  aria-label="그림 더 추가하기"
                >
                  <span className="btn-emoji">➕</span>
                  {isModeB && <span>그림 더 추가</span>}
                </button>
              ) : (
                <p style={{ fontSize: '0.95rem', color: '#666', textAlign: 'center' }}>6장이 다 찼어요!</p>
              )}
            </div>
          </>
        )}
      </div>
      <input
        ref={fileRef}
        type="file"
        accept="image/*"
        multiple
        style={{ display: 'none' }}
        onChange={onFile}
      />
    </div>
  );
}
