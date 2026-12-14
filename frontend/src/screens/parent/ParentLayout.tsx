import { useEffect, useState } from 'react';
import { NavLink, Outlet, Link } from 'react-router-dom';
import { useApp } from '../../lib/store';

export default function ParentLayout() {
  const { logout } = useApp();
  const [confirming, setConfirming] = useState(false);

  useEffect(() => {
    if (!confirming) return;
    const t = setTimeout(() => setConfirming(false), 5000);
    return () => clearTimeout(t);
  }, [confirming]);

  return (
    <div className="parent-root">
      <header className="parent-header">
        <span className="parent-brand">StorySeed 부모 포털</span>
        <span className="parent-credit-badge">무료 체험 3권 남음</span>
        {/* TODO(credits): 백엔드 크레딧 API 구현 시 실제 잔여 크레딧 연동 (P-10) */}
        <Link className="parent-exit" to="/">아이 화면으로 ↩</Link>
        {confirming ? (
          <span style={{ display: 'inline-flex', gap: '0.4rem', alignItems: 'center', marginLeft: '0.5rem' }}>
            <button
              type="button"
              onClick={logout}
              style={{ padding: '0.35rem 0.8rem', borderRadius: 999, border: 'none', background: '#e5484d', color: '#fff', cursor: 'pointer', fontSize: '0.9rem', fontWeight: 700 }}
            >
              정말 나갈까요?
            </button>
            <button
              type="button"
              onClick={() => setConfirming(false)}
              style={{ padding: '0.35rem 0.8rem', borderRadius: 999, border: 'none', background: '#f0f0f0', color: '#555', cursor: 'pointer', fontSize: '0.9rem' }}
            >
              취소
            </button>
          </span>
        ) : (
          <button
            type="button"
            onClick={() => setConfirming(true)}
            style={{ marginLeft: '0.5rem', padding: '0.35rem 0.8rem', borderRadius: 999, border: '1px solid #ddd', background: 'transparent', color: '#666', cursor: 'pointer', fontSize: '0.9rem' }}
          >
            로그아웃
          </button>
        )}
      </header>
      <nav className="parent-nav">
        <NavLink
          to="/parent/children"
          className={({ isActive }) => (isActive ? 'active' : '')}
        >
          자녀 관리
        </NavLink>
        <NavLink
          to="/parent/books"
          className={({ isActive }) => (isActive ? 'active' : '')}
        >
          책 보관함
        </NavLink>
        <NavLink
          to="/parent/artworks"
          className={({ isActive }) => (isActive ? 'active' : '')}
        >
          그림 보기
        </NavLink>
        <NavLink
          to="/parent/approvals"
          className={({ isActive }) => (isActive ? 'active' : '')}
        >
          승인 대기
        </NavLink>
      </nav>
      <main>
        <Outlet />
      </main>
    </div>
  );
}
