import { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { getChildren, listProjects, listArtworks, createProjectFromArtworks, ApiError } from '../../lib/api';
import { getDefaultPageCount } from '../../lib/pageCount';
import type { Child, ProjectDto, ArtworkDto } from '../../lib/api';
import { useApp } from '../../lib/store';

function ArtworkCompare({ artwork }: { artwork: ArtworkDto }) {
  const [viewMode, setViewMode] = useState<'side' | 'overlay'>('side');
  const [pos, setPos] = useState(50);

  if (!artwork.enhanced_url) {
    return (
      <div>
        <img
          src={artwork.original_url || undefined}
          alt="아이가 그린 그림"
          style={{ maxWidth: '100%', borderRadius: 12, display: 'block' }}
        />
        <div
          style={{
            marginTop: 8,
            padding: '8px 12px',
            backgroundColor: '#FFF8E1',
            borderRadius: 8,
            fontSize: '0.85rem',
            color: '#8D6E63',
            display: 'inline-block',
          }}
        >
          🪄 아직 다듬는 중이에요
        </div>
      </div>
    );
  }

  return (
    <div>
      <div style={{ display: 'flex', gap: 8, marginBottom: 12 }}>
        <button
          type="button"
          className={`parent-btn ${viewMode === 'side' ? 'primary' : 'ghost'}`}
          onClick={() => setViewMode('side')}
          style={{ fontSize: '0.85rem', padding: '4px 10px' }}
        >
          나란히 보기
        </button>
        <button
          type="button"
          className={`parent-btn ${viewMode === 'overlay' ? 'primary' : 'ghost'}`}
          onClick={() => setViewMode('overlay')}
          style={{ fontSize: '0.85rem', padding: '4px 10px' }}
        >
          겹쳐 보기
        </button>
      </div>

      {viewMode === 'side' ? (
        <div>
          <div style={{ display: 'flex', gap: 12 }}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <img
                src={artwork.original_url || undefined}
                alt="아이가 그린 그림"
                style={{ width: '100%', borderRadius: 12, display: 'block' }}
              />
            </div>
            <div style={{ flex: 1, minWidth: 0 }}>
              <img
                src={artwork.enhanced_url}
                alt="동화책 그림으로 다듬은 모습"
                style={{ width: '100%', borderRadius: 12, display: 'block' }}
              />
            </div>
          </div>
          <div style={{ display: 'flex', gap: 12, marginTop: 6 }}>
            <div style={{ flex: 1, fontSize: '0.85rem', color: '#666', textAlign: 'center' }}>
              아이가 그린 그림
            </div>
            <div style={{ flex: 1, fontSize: '0.85rem', color: '#666', textAlign: 'center' }}>
              동화책 그림으로 다듬은 모습
            </div>
          </div>
        </div>
      ) : (
        <div>
          <div
            style={{
              position: 'relative',
              overflow: 'hidden',
              borderRadius: 12,
            }}
          >
            <img
              src={artwork.enhanced_url}
              alt="동화책 그림으로 다듬은 모습"
              style={{ display: 'block', width: '100%' }}
            />
            <div
              style={{
                position: 'absolute',
                inset: 0,
                width: '100%',
                clipPath: `inset(0 ${100 - pos}% 0 0)`,
                overflow: 'hidden',
              }}
            >
              <img
                src={artwork.original_url || undefined}
                alt=""
                style={{
                  display: 'block',
                  width: '100%',
                  height: '100%',
                  objectFit: 'cover',
                }}
              />
            </div>
          </div>
          <input
            type="range"
            min={0}
            max={100}
            value={pos}
            onChange={(e) => setPos(Number(e.target.value))}
            aria-label="원본과 보정본 비교 슬라이더"
            style={{ width: '100%', marginTop: 8 }}
          />
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              fontSize: '0.85rem',
              color: '#666',
              marginTop: 4,
            }}
          >
            <span>← 아이가 그린 그림</span>
            <span>동화책 그림으로 다듬은 모습 →</span>
          </div>
        </div>
      )}
    </div>
  );
}

function getModeLabel(mode: ProjectDto['artwork_mode']): string {
  switch (mode) {
    case 'preserve':
      return '그림 그대로';
    case 'enhance':
      return '다듬은 그림';
    case 'both':
      return '둘 다';
    default:
      return '둘 다';
  }
}

export default function P07_Artworks() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { parentToken, setParentToken, setCurrentChild, updateDraft, resetDraft } = useApp();

  const [children, setChildren] = useState<Child[]>([]);
  const [selectedChildId, setSelectedChildId] = useState<string | number>('');
  const [projects, setProjects] = useState<ProjectDto[]>([]);
  const [artworksMap, setArtworksMap] = useState<Record<string, ArtworkDto[]>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // 선택 모드: 이미 올린 그림을 골라 새 이야기를 만든다
  const [selectMode, setSelectMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    if (!parentToken) {
      navigate('/parent/gate');
      return;
    }

    const fetchChildren = async () => {
      try {
        const childData = await getChildren();
        if (cancelled) return;
        setChildren(childData);

        const paramChildId = searchParams.get('child');
        const matchingChild = childData.find(
          (c) => String(c.id) === String(paramChildId)
        );
        if (cancelled) return;
        setSelectedChildId(matchingChild ? matchingChild.id : childData[0]?.id ?? '');
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          setParentToken(null);
          navigate('/parent/gate');
        } else {
          setError('그림을 불러오지 못했어요.');
        }
      }
    };

    fetchChildren();

    return () => {
      cancelled = true;
    };
  }, [parentToken, navigate, setParentToken, searchParams]);

  useEffect(() => {
    if (!selectedChildId) {
      setLoading(false);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setError(null);

    const fetchProjects = async () => {
      try {
        const projectData = await listProjects(selectedChildId);

        const projectsWithArtworks = await Promise.all(
          projectData.map(async (project) => {
            const artworks = await listArtworks(String(project.id));
            return { project, artworks };
          })
        );

        if (cancelled) return;

        const filtered = projectsWithArtworks.filter(
          ({ artworks }) => artworks.length > 0
        );

        setProjects(filtered.map(({ project }) => project));

        const artMap: Record<string, ArtworkDto[]> = {};
        filtered.forEach(({ project, artworks }) => {
          artMap[String(project.id)] = artworks;
        });
        setArtworksMap(artMap);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          setParentToken(null);
          navigate('/parent/gate');
        } else {
          setError('그림을 불러오지 못했어요.');
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    };

    fetchProjects();

    return () => {
      cancelled = true;
    };
  }, [selectedChildId, navigate, setParentToken]);

  const handleChildSelect = (childId: string | number) => {
    setSelectedChildId(childId);
    setSelectedIds([]); // 자녀를 바꾸면 선택을 비운다
    setCreateError(null);
  };

  const MAX_PICK = 6;

  const toggleArtwork = (artworkId: string) => {
    setCreateError(null);
    setSelectedIds((prev) => {
      if (prev.includes(artworkId)) return prev.filter((x) => x !== artworkId);
      if (prev.length >= MAX_PICK) return prev;
      return [...prev, artworkId];
    });
  };

  // 같은 그림(content_hash)이 두 권 이상의 책에 들어 있으면 "이미 쓴 그림"으로 표시한다(참고용 — 선택은 막지 않는다)
  const hashProjectCount: Record<string, number> = {};
  Object.values(artworksMap).forEach((arts) => {
    const seen = new Set<string>();
    arts.forEach((a) => {
      if (seen.has(a.content_hash)) return;
      seen.add(a.content_hash);
      hashProjectCount[a.content_hash] = (hashProjectCount[a.content_hash] ?? 0) + 1;
    });
  });

  const startNewStory = async () => {
    if (selectedIds.length === 0 || !selectedChildId) return;
    setCreating(true);
    setCreateError(null);
    try {
      // 이 화면에도 길이 선택 UI가 없으므로 마지막으로 고른 값(C02에서 저장)을 그대로 따른다
      const targetPageCount = getDefaultPageCount();
      const result = await createProjectFromArtworks(selectedChildId, { artwork_ids: selectedIds, target_page_count: targetPageCount });
      const child = children.find((c) => String(c.id) === String(selectedChildId));
      if (child) setCurrentChild(child);
      // 이전 작업의 jobId가 남아 있으면 안 되므로 draft를 비우고 새로 심는다
      resetDraft();
      updateDraft({ projectId: result.id, reusedArtworks: true, noArtwork: false, targetPageCount });
      navigate('/tell');
    } catch (err) {
      setCreating(false);
      if (err instanceof ApiError && err.status === 401) {
        setParentToken(null);
        navigate('/parent/gate');
      } else {
        setCreateError('새 이야기를 시작하지 못했어요. 잠시 후 다시 해주세요.');
      }
    }
  };

  return (
    <div>
      <button
        type="button"
        className="parent-btn ghost"
        onClick={() => navigate('/parent/books')}
        style={{ marginBottom: 16 }}
      >
        ← 책 보관함
      </button>

      <div className="parent-title">그림 보기</div>
      <div className="parent-subtitle">
        아이가 그린 그림과, 동화책 그림으로 다듬은 모습을 나란히 볼 수 있어요.
      </div>
      <div style={{ margin: '12px 0' }}>
        <button
          type="button"
          className={`parent-btn ${selectMode ? 'primary' : 'ghost'}`}
          aria-pressed={selectMode}
          onClick={() => {
            setSelectMode((v) => !v);
            setSelectedIds([]);
            setCreateError(null);
          }}
          style={{ minHeight: 44 }}
        >
          {selectMode ? '✕ 고르기 그만두기' : '✨ 그림 골라 새 이야기 만들기'}
        </button>
        {selectMode && (
          <div className="parent-hint" style={{ marginTop: 6 }}>
            새 이야기에 넣을 그림을 1~6장 고르세요. 원본은 그대로 남아요.
          </div>
        )}
      </div>

      {children.length > 1 && (
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', margin: '16px 0' }}>
          {children.map((child) => (
            <button
              key={child.id}
              type="button"
              className="parent-tag"
              aria-pressed={selectedChildId === child.id}
              onClick={() => handleChildSelect(child.id)}
              style={{
                cursor: 'pointer',
                backgroundColor:
                  selectedChildId === child.id ? '#4A90D9' : undefined,
                color: selectedChildId === child.id ? '#fff' : undefined,
                border: 'none',
                padding: '6px 12px',
                borderRadius: 16,
                fontSize: '0.9rem',
              }}
            >
              {child.nickname}
            </button>
          ))}
        </div>
      )}

      {loading ? (
        <div className="parent-hint">불러오는 중...</div>
      ) : error ? (
        <div className="parent-error">{error}</div>
      ) : projects.length === 0 ? (
        <div className="parent-empty">
          아직 올린 그림이 없어요. 아이와 함께 첫 그림을 올려 보세요.
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {projects.map((project) => (
            <div key={project.id} className="parent-card">
              <div className="parent-card-row">
                <h3 style={{ margin: 0, fontSize: '1.1rem' }}>
                  {project.title_hint || '제목 없는 이야기'}
                </h3>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  {project.created_at && (
                    <span style={{ fontSize: '0.85rem', color: '#666' }}>
                      {new Date(project.created_at).toLocaleDateString('ko-KR')}
                    </span>
                  )}
                  <span className="parent-tag">
                    {getModeLabel(project.artwork_mode)}
                  </span>
                </div>
              </div>
              <div
                style={{
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 16,
                  marginTop: 12,
                }}
              >
                {(artworksMap[String(project.id)] || []).map((artwork) => (
                  <div key={artwork.id} style={{ position: 'relative' }}>
                    {selectMode ? (
                      <label
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          gap: 8,
                          minHeight: 44,
                          cursor: 'pointer',
                          marginBottom: 6,
                        }}
                      >
                        <input
                          type="checkbox"
                          checked={selectedIds.includes(artwork.id)}
                          onChange={() => toggleArtwork(artwork.id)}
                          aria-label="이 그림 고르기"
                          style={{ width: 24, height: 24, minWidth: 24, minHeight: 24 }}
                        />
                        <span style={{ fontSize: '0.9rem', color: '#555' }}>이 그림 고르기</span>
                        {(hashProjectCount[artwork.content_hash] ?? 0) > 1 && (
                          <span className="parent-tag" style={{ fontSize: '0.75rem' }}>이미 쓴 그림</span>
                        )}
                      </label>
                    ) : (
                      (hashProjectCount[artwork.content_hash] ?? 0) > 1 && (
                        <div style={{ marginBottom: 6 }}>
                          <span className="parent-tag" style={{ fontSize: '0.75rem' }}>이미 쓴 그림</span>
                        </div>
                      )
                    )}
                    <ArtworkCompare artwork={artwork} />
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}
      {selectMode && (
        <>
          {/* 고정 바에 가려지지 않도록 여백 */}
          <div style={{ height: 96 }} aria-hidden="true" />
          <div
            style={{
              position: 'fixed',
              left: 0,
              right: 0,
              bottom: 0,
              padding: '12px 16px',
              background: '#fff',
              borderTop: '1px solid #eee',
              boxShadow: '0 -2px 8px rgba(0,0,0,0.06)',
              zIndex: 20,
            }}
          >
            {createError && (
              <div className="parent-error" style={{ marginBottom: 8 }}>{createError}</div>
            )}
            <button
              type="button"
              className="parent-btn primary"
              disabled={selectedIds.length === 0 || creating}
              onClick={startNewStory}
              style={{ width: '100%', minHeight: 48, fontSize: '1rem' }}
            >
              {creating ? '만드는 중…' : `✨ 이 그림으로 새 이야기 만들기 (${selectedIds.length}장)`}
            </button>
          </div>
        </>
      )}
    </div>
  );
}
