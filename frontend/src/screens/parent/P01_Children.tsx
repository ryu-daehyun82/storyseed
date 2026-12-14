import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { createChild, getChildren, updateChild, type Child } from '../../lib/api';

const AVATAR_KEYS = ['bear', 'rabbit', 'cat', 'dog', 'fox', 'lion', 'panda', 'unicorn'] as const;
const AVATAR_EMOJI: Record<string, string> = {
  bear: '🐻',
  rabbit: '🐰',
  cat: '🐱',
  dog: '🐶',
  fox: '🦊',
  lion: '🦁',
  panda: '🐼',
  unicorn: '🦄',
};

interface ChildFormProps {
  initial?: Child;
  onSaved: () => void;
  onCancel: () => void;
}

function ChildForm({ initial, onSaved, onCancel }: ChildFormProps) {
  const [nickname, setNickname] = useState(initial?.nickname ?? '');
  const [birthMonth, setBirthMonth] = useState(initial?.birth_year_month.slice(0, 7) ?? '');
  const [avatarKey, setAvatarKey] = useState(initial?.avatar_key ?? 'bear');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    if (!nickname.trim() || !birthMonth) {
      setError('닉네임과 출생연월을 입력해 주세요.');
      return;
    }
    setBusy(true);
    setError(null);
    const birthYearMonth = `${birthMonth}-01`;
    try {
      if (initial) {
        await updateChild(initial.id, {
          nickname: nickname.trim(),
          birth_year_month: birthYearMonth,
          avatar_key: avatarKey,
        });
      } else {
        await createChild({
          nickname: nickname.trim(),
          birth_year_month: birthYearMonth,
          avatar_key: avatarKey,
        });
      }
      onSaved();
    } catch {
      setError('저장에 실패했어요. 다시 시도해 주세요.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={handleSubmit} className="parent-card">
      <label className="parent-label">닉네임</label>
      <input
        type="text"
        className="parent-field"
        value={nickname}
        onChange={(e) => setNickname(e.target.value)}
      />
      <label className="parent-label">출생연월</label>
      <input
        type="month"
        className="parent-field"
        value={birthMonth}
        onChange={(e) => setBirthMonth(e.target.value)}
      />
      <label className="parent-label">아바타</label>
      <div className="parent-tag-row">
        {AVATAR_KEYS.map((key) => (
          <button
            key={key}
            type="button"
            className={`parent-tag${avatarKey === key ? ' on' : ''}`}
            onClick={() => setAvatarKey(key)}
          >
            {AVATAR_EMOJI[key]} {key}
          </button>
        ))}
      </div>
      {error && <p className="parent-error">{error}</p>}
      <div className="parent-card-row">
        <button type="submit" className="parent-btn primary" disabled={busy}>
          저장
        </button>
        <button type="button" className="parent-btn ghost" onClick={onCancel}>
          취소
        </button>
      </div>
    </form>
  );
}

export default function P01_Children() {
  const [children, setChildren] = useState<Child[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showAddForm, setShowAddForm] = useState(false);
  const [editingChild, setEditingChild] = useState<Child | null>(null);
  const navigate = useNavigate();

  const loadChildren = async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await getChildren();
      setChildren(data);
    } catch {
      setError('자녀 목록을 불러오지 못했어요.');
      setChildren([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadChildren();
  }, []);

  const handleSaved = () => {
    setShowAddForm(false);
    setEditingChild(null);
    void loadChildren();
  };

  const formatBirth = (birthYearMonth: string) => {
    const parts = birthYearMonth.split('-');
    if (parts.length >= 2) {
      return `${parts[0]}년 ${parseInt(parts[1], 10)}월`;
    }
    return birthYearMonth;
  };

  return (
    <>
      <h1 className="parent-title">자녀 관리</h1>
      <p className="parent-subtitle">자녀 프로필과 안전 설정을 관리해요.</p>

      {error && <p className="parent-error">{error}</p>}

      {loading ? (
        <p className="parent-hint">불러오는 중...</p>
      ) : (
        <>
          {children.length === 0 && (
            <div className="parent-empty">등록된 자녀가 없어요. 아래에서 추가해 주세요.</div>
          )}
          <div className="parent-list">
            {children.map((child) => (
              <div key={child.id} className="parent-card">
                <div className="parent-card-row">
                  <span className="parent-avatar">
                    {AVATAR_EMOJI[child.avatar_key] ?? '🙂'}
                  </span>
                  <div style={{ flex: 1 }}>
                    <strong>{child.nickname}</strong>
                    <div className="parent-hint">{formatBirth(child.birth_year_month)}</div>
                  </div>
                  <button
                    type="button"
                    className="parent-btn ghost"
                    onClick={() => setEditingChild(child)}
                  >
                    수정
                  </button>
                  <button
                    type="button"
                    className="parent-btn"
                    onClick={() => navigate(`/parent/children/${child.id}/safety`)}
                  >
                    안전 설정
                  </button>
                  <button
                    type="button"
                    className="parent-btn"
                    onClick={() => navigate(`/parent/children/${child.id}/characters`)}
                  >
                    캐릭터
                  </button>
                </div>
              </div>
            ))}
          </div>

          {!showAddForm && !editingChild && (
            <button type="button" className="parent-btn primary" onClick={() => setShowAddForm(true)}>
              자녀 추가
            </button>
          )}

          {showAddForm && (
            <ChildForm
              onSaved={handleSaved}
              onCancel={() => setShowAddForm(false)}
            />
          )}

          {editingChild && (
            <ChildForm
              initial={editingChild}
              onSaved={handleSaved}
              onCancel={() => setEditingChild(null)}
            />
          )}
        </>
      )}
    </>
  );
}
