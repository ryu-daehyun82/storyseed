import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { listProjects, listArtworks, createProjectFromArtworks } from '../lib/api';
import { getDefaultPageCount } from '../lib/pageCount';
import type { ProjectDto, ArtworkDto } from '../lib/api';
import { useApp } from '../lib/store';

export default function C09_PickArtwork() {
  const { currentChild, ageMode, updateDraft, resetDraft } = useApp();
  const navigate = useNavigate();
  const [artworks, setArtworks] = useState<ArtworkDto[]>([]);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<boolean>(false);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      if (!currentChild) {
        if (!cancelled) {
          setLoading(false);
        }
        return;
      }

      try {
        const projs: ProjectDto[] = await listProjects(currentChild.id);
        const lists = await Promise.all(
          projs.map((p) => listArtworks(String(p.id)).catch(() => [] as ArtworkDto[]))
        );
        const flat = lists.flat();
        // 같은 그림(content_hash)은 아이에게 한 번만 보여준다
        const seen = new Set<string>();
        const deduped: ArtworkDto[] = [];
        for (const art of flat) {
          if (!seen.has(art.content_hash)) {
            seen.add(art.content_hash);
            deduped.push(art);
          }
        }
        if (!cancelled) {
          setArtworks(deduped);
          setError(null);
        }
      } catch {
        if (!cancelled) {
          setError('앗, 그림을 못 가져왔어요. 다시 해볼까요? 🌱');
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }

    load();
    return () => {
      cancelled = true;
    };
  }, [currentChild]);

  const MAX_PICK = 6;

  function toggle(id: string) {
    setSelectedIds((prev) => {
      if (prev.includes(id)) {
        return prev.filter((x) => x !== id);
      }
      if (prev.length >= MAX_PICK) {
        return prev;
      }
      return [...prev, id];
    });
  }

  async function onMake() {
    if (!currentChild || selectedIds.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      // 이 화면에는 길이 선택 UI가 없으므로 아이가 마지막으로 고른 값(C02에서 저장)을 그대로 따른다
      const targetPageCount = getDefaultPageCount();
      const result = await createProjectFromArtworks(currentChild.id, { artwork_ids: selectedIds, target_page_count: targetPageCount });
      // 이전 작업의 jobId가 남아 있으면 안 되므로 draft를 비우고 새로 심는다
      resetDraft();
      updateDraft({ projectId: result.id, reusedArtworks: true, noArtwork: false, targetPageCount });
      navigate('/tell');
    } catch {
      setBusy(false);
      setError('앗, 잘 안 됐어요. 다시 해볼까요? 🌱');
    }
  }

  const modeA = ageMode === 'A';

  return (
    <div className="screen">
      <div className="top-bar">
        <button className="btn btn-back" aria-label="뒤로" onClick={() => navigate(-1)}>
          ⬅️
        </button>
      </div>
      <div className="screen-center fade-in">
        {!modeA && <p className="title">전에 그린 그림을 골라 봐!</p>}
        {error && (
          <div
            role="alert"
            style={{
              background: '#fff4f2',
              border: '2px solid #ffc9bf',
              borderRadius: '1rem',
              padding: '0.9rem 1rem',
              textAlign: 'center',
            }}
          >
            <p>{error}</p>
          </div>
        )}
        {loading ? (
          <p className="subtitle">그림을 찾는 중이에요… 🎨</p>
        ) : artworks.length === 0 ? (
          <>
            <p className="subtitle">아직 그린 그림이 없어요. 먼저 그림을 올려 볼까요? 🌱</p>
            <button className="btn btn-sky" onClick={() => navigate('/draw')}>
              <span className="btn-emoji">📷</span>
              <span>그림 올리기</span>
            </button>
          </>
        ) : (
          <>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.75rem', justifyContent: 'center' }}>
              {artworks.map((a, i) => {
                const selected = selectedIds.includes(a.id);
                return (
                  <button
                    type="button"
                    key={a.id}
                    aria-pressed={selected}
                    aria-label={`그림 ${i + 1} 고르기`}
                    onClick={() => toggle(a.id)}
                    style={{
                      position: 'relative',
                      width: 116,
                      height: 116,
                      padding: 0,
                      borderRadius: '0.9rem',
                      overflow: 'hidden',
                      cursor: 'pointer',
                      background: '#f7f7f7',
                      border: selected ? '4px solid #ff8a7a' : '4px solid transparent',
                    }}
                  >
                    <img
                      src={a.thumb_url || a.original_url || undefined}
                      alt=""
                      style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
                    />
                    {selected && (
                      <span
                        aria-hidden="true"
                        style={{
                          position: 'absolute',
                          top: 4,
                          right: 4,
                          width: 30,
                          height: 30,
                          borderRadius: '50%',
                          background: '#ff8a7a',
                          color: '#fff',
                          fontSize: '1rem',
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                        }}
                      >
                        ✓
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
            <p style={{ fontSize: '0.95rem', color: '#666', textAlign: 'center' }}>
              {selectedIds.length}장 골랐어요 (6장까지)
            </p>
            <button
              className="btn btn-big btn-coral"
              onClick={onMake}
              disabled={busy || selectedIds.length === 0}
            >
              <span className="btn-emoji">✨</span>
              <span>{busy ? '만드는 중…' : '이 그림으로 이야기 만들래!'}</span>
            </button>
          </>
        )}
      </div>
    </div>
  );
}
