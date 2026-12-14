import { useNavigate } from 'react-router-dom';
import { useApp } from '../lib/store';
import { PARENT_GATE_ENABLED } from '../lib/config';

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

export default function C01_Home() {
  const { currentChild, ageMode, resetDraft } = useApp();
  const navigate = useNavigate();

  const avatarKey = currentChild?.avatar_key ?? '';
  const avatarEmoji = AVATARS[avatarKey] ?? '🙂';
  const isModeB = ageMode === 'B';

  return (
    <div className="screen">
      <div className="top-bar">
        <button
          className="btn btn-back"
          aria-label="친구 바꾸기"
          onClick={() => navigate('/children')}
        >
          {avatarEmoji}
        </button>
        {isModeB && (
          <p className="subtitle">안녕, {currentChild?.nickname}!</p>
        )}
        <button
          className="btn btn-back"
          aria-label="부모님 포털"
          onClick={() => navigate(PARENT_GATE_ENABLED ? '/parent/gate' : '/parent/children')}
          style={{ fontSize: '1rem' }}
        >
          부모님
        </button>
      </div>
      <div className="screen-center fade-in">
        {isModeB ? (
          <h1 className="title">무엇을 해볼까?</h1>
        ) : (
          <div style={{ fontSize: '4rem', lineHeight: 1.4 }}>
            <span aria-hidden="true">👋</span>
            <span aria-hidden="true"> {avatarEmoji}</span>
          </div>
        )}
        <button
          className="btn btn-big btn-coral"
          onClick={() => {
            resetDraft();
            navigate('/draw');
          }}
          aria-label="새 이야기 만들기"
        >
          <span className="btn-emoji">✏️</span>
          {isModeB && <span>새 이야기 만들기</span>}
        </button>
        <button
          className="btn btn-big btn-sky"
          onClick={() => navigate('/shelf')}
          aria-label="내 책장"
        >
          <span className="btn-emoji">📚</span>
          {isModeB && <span>내 책장</span>}
        </button>
      </div>
    </div>
  );
}
