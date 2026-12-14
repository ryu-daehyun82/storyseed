import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { createChild, getChildren, type Child } from '../lib/api';
import { useApp } from '../lib/store';

const AVATARS: Record<string, string> = {
  bear: '🐻',
  rabbit: '🐰',
  cat: '🐱',
  dog: '🐶',
  fox: '🦊',
  lion: '🦁',
  panda: '🐼',
  unicorn: '🦄',
};

function avatarEmoji(key: string): string {
  return AVATARS[key] ?? '🙂';
}

function modeFor(birthYearMonth: string): 'A' | 'B' {
  try {
    const [yearStr, monthStr] = birthYearMonth.split('-');
    const year = parseInt(yearStr, 10);
    const month = parseInt(monthStr, 10);

    if (isNaN(year) || isNaN(month)) return 'B';

    const now = new Date();
    const currentYear = now.getFullYear();
    const currentMonth = now.getMonth() + 1;

    let age = currentYear - year;
    if (currentMonth < month) {
      age -= 1;
    }

    return age <= 5 ? 'A' : 'B';
  } catch {
    return 'B';
  }
}

export default function ChildSelect() {
  const [children, setChildren] = useState<Child[] | null>(null);
  const [errored, setErrored] = useState(false);
  const { setCurrentChild, setAgeMode, logout } = useApp();
  const [confirming, setConfirming] = useState(false);
  const navigate = useNavigate();

  const [showForm, setShowForm] = useState(false);
  const [nickname, setNickname] = useState('');
  const [birthMonth, setBirthMonth] = useState('');
  const [avatarKey, setAvatarKey] = useState('bear');
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const fetchChildren = async () => {
    setErrored(false);
    setChildren(null);
    try {
      const data = await getChildren();
      setChildren(data);
    } catch {
      setErrored(true);
    }
  };

  useEffect(() => {
    fetchChildren();
  }, []);

  useEffect(() => {
    if (!confirming) return;
    const t = setTimeout(() => setConfirming(false), 5000);
    return () => clearTimeout(t);
  }, [confirming]);

  const handlePick = (child: Child) => {
    setCurrentChild(child);
    setAgeMode(modeFor(child.birth_year_month));
    navigate('/');
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const trimmedNickname = nickname.trim();
    if (!trimmedNickname || !birthMonth) {
      setFormError('별명과 출생연월을 입력해 주세요.');
      return;
    }
    setBusy(true);
    setFormError(null);
    try {
      const child = await createChild({
        nickname: trimmedNickname,
        birth_year_month: `${birthMonth}-01`,
        avatar_key: avatarKey,
      });
      handlePick(child);
    } catch {
      setFormError('등록에 실패했어요. 다시 시도해 주세요.');
      setBusy(false);
    }
  };

  const renderForm = () => (
    <form
      onSubmit={handleCreate}
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: '12px',
        width: '100%',
        maxWidth: '320px',
        margin: '0 auto',
        padding: '16px',
        background: '#fff',
        borderRadius: '16px',
        boxShadow: '0 4px 12px rgba(0,0,0,0.1)',
      }}
    >
      <label style={{ fontSize: '0.9rem', fontWeight: 600 }}>별명</label>
      <input
        type="text"
        value={nickname}
        onChange={(e) => setNickname(e.target.value)}
        placeholder="아이 별명"
        autoCapitalize="off"
        autoCorrect="off"
        style={{ minHeight: 44, padding: '8px 12px', borderRadius: '8px', border: '1px solid #ddd', fontSize: '1rem' }}
      />

      <label style={{ fontSize: '0.9rem', fontWeight: 600 }}>출생연월</label>
      <input
        type="month"
        value={birthMonth}
        onChange={(e) => setBirthMonth(e.target.value)}
        style={{ minHeight: 44, padding: '8px 12px', borderRadius: '8px', border: '1px solid #ddd', fontSize: '1rem' }}
      />

      <label style={{ fontSize: '0.9rem', fontWeight: 600 }}>아바타 선택</label>
      <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
        {Object.entries(AVATARS).map(([key, emoji]) => (
          <button
            key={key}
            type="button"
            onClick={() => setAvatarKey(key)}
            style={{
              minHeight: 44,
              minWidth: 44,
              fontSize: '1.4rem',
              borderRadius: '12px',
              border: key === avatarKey ? '2px solid #ff7b6b' : '2px solid transparent',
              background: key === avatarKey ? '#fff0ee' : '#f7f7f7',
              cursor: 'pointer',
            }}
          >
            {emoji}
          </button>
        ))}
      </div>

      {formError && (
        <p style={{ color: '#e74c3c', fontSize: '0.85rem', margin: 0 }}>{formError}</p>
      )}

      <div style={{ display: 'flex', gap: '8px' }}>
        <button
          type="submit"
          className="btn btn-coral"
          disabled={busy}
          style={{ flex: 1, minHeight: 44 }}
        >
          {busy ? '저장 중...' : '저장'}
        </button>
        <button
          type="button"
          className="btn btn-peach"
          onClick={() => {
            setShowForm(false);
            setFormError(null);
            setNickname('');
            setBirthMonth('');
            setAvatarKey('bear');
          }}
          style={{ flex: 1, minHeight: 44 }}
        >
          취소
        </button>
      </div>
    </form>
  );

  if (children === null && !errored) {
    return (
      <div className="screen">
        <div className="screen-center fade-in">
          <div style={{ fontSize: '3rem', marginBottom: '1rem' }}>⏳</div>
          <p className="subtitle">친구들을 불러오고 있어요…</p>
        </div>
      </div>
    );
  }

  if (errored) {
    return (
      <div className="screen">
        <div className="screen-center fade-in">
          <div className="empty-state">
            <div style={{ fontSize: '3rem', marginBottom: '1rem' }}>🌈</div>
            <p className="subtitle">앗, 다시 한번 해볼까요?</p>
            <button
              type="button"
              className="btn btn-big btn-peach"
              onClick={fetchChildren}
              style={{ marginTop: '1rem' }}
            >
              다시 하기
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (children && children.length === 0) {
    return (
      <div className="screen">
        <div className="screen-center fade-in">
          <div className="empty-state">
            <div style={{ fontSize: '3rem', marginBottom: '1rem' }}>🧸</div>
            <p className="subtitle">
              {showForm ? '아이 정보를 입력해 주세요' : '아이를 등록하면 이야기를 만들 수 있어요'}
            </p>
            {!showForm ? (
              <button
                type="button"
                className="btn btn-big btn-coral"
                onClick={() => setShowForm(true)}
                style={{ minHeight: 44 }}
              >
                아이 등록하기
              </button>
            ) : (
              renderForm()
            )}
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="screen">
      <div className="screen-center fade-in">
        <p className="title">누구랑 놀까요?</p>
        <div className="card-row">
          {children?.map((child) => (
            <button
              key={child.id}
              type="button"
              className="avatar-card"
              onClick={() => handlePick(child)}
            >
              <span className="avatar-emoji">{avatarEmoji(child.avatar_key)}</span>
              <span className="avatar-name">{child.nickname}</span>
            </button>
          ))}
        </div>
        <div style={{ textAlign: 'center', marginTop: '12px' }}>
          {!showForm ? (
            <button
              type="button"
              className="btn btn-peach"
              onClick={() => setShowForm(true)}
              style={{ minHeight: 44 }}
            >
              + 아이 추가
            </button>
          ) : (
            renderForm()
          )}
        </div>
        {confirming ? (
          <div style={{ display: 'flex', gap: '0.5rem', marginTop: '2rem', alignItems: 'center' }}>
            <button
              type="button"
              onClick={logout}
              style={{ padding: '0.4rem 0.9rem', borderRadius: 999, border: 'none', background: '#e5484d', color: '#fff', cursor: 'pointer', fontSize: '0.85rem', fontWeight: 700 }}
            >
              정말 나갈까요?
            </button>
            <button
              type="button"
              onClick={() => setConfirming(false)}
              style={{ padding: '0.4rem 0.9rem', borderRadius: 999, border: 'none', background: '#f0f0f0', color: '#555', cursor: 'pointer', fontSize: '0.85rem' }}
            >
              취소
            </button>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => setConfirming(true)}
            style={{ marginTop: '2rem', background: 'none', border: 'none', color: '#aaa', fontSize: '0.85rem', textDecoration: 'underline', cursor: 'pointer' }}
          >
            다른 계정으로 시작하기
          </button>
        )}
      </div>
    </div>
  );
}
