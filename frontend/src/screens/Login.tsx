import { useState } from 'react';
import { useNavigate, Link } from 'react-router-dom';
import type { FormEvent } from 'react';
import { login, demoLogin, ApiError } from '../lib/api';
import * as safeStorage from '../lib/safeStorage';
import { useApp } from '../lib/store';

function describeError(err: unknown): string {
  if (err instanceof ApiError) return `(E: ${err.status})`;
  const msg = err instanceof Error ? err.message.toLowerCase() : '';
  if (err instanceof TypeError || msg.includes('fetch') || msg.includes('network')) {
    return '(E: network)';
  }
  if (msg.includes('quota') || msg.includes('storage') || msg.includes('quotaexceeded')) {
    return '(E: storage)';
  }
  return '(E: unknown)';
}

export default function Login() {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [errorHint, setErrorHint] = useState('');
  const [storageBlocked] = useState(() => !safeStorage.isPersistent());
  const navigate = useNavigate();
  const { setAuthToken } = useApp();

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setBusy(true);
    setErrorMsg('');
    setErrorHint('');
    try {
      const res = await login(email, password);
      setAuthToken(res.access_token);
      setErrorHint('');
      navigate('/children');
    } catch (err: unknown) {
      setErrorMsg('앗, 다시 한번 확인해 볼까요?');
      setErrorHint(describeError(err));
    } finally {
      setBusy(false);
    }
  };

  const handleDemoLogin = async () => {
    setBusy(true);
    setErrorMsg('');
    setErrorHint('');
    try {
      const res = await demoLogin();
      setAuthToken(res.access_token);
      setErrorHint('');
      navigate('/children');
    } catch (err: unknown) {
      setErrorMsg('데모 입장이 잠시 안 돼요. 조금 뒤에 다시 해볼까요?');
      setErrorHint(describeError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="screen">
      <div className="screen-center fade-in">
        <div style={{ fontSize: '4rem', marginBottom: '1rem' }}>🌱</div>
        <h1 className="title">스토리씨드</h1>
        <p className="subtitle">아이의 그림이 동화책이 돼요</p>

        <form onSubmit={handleSubmit} style={{ display:'flex', flexDirection:'column', gap:'14px', width:'100%', marginTop:'1rem' }}>
          <input
            type="text"
            autoCapitalize="none"
            autoCorrect="off"
            autoComplete="username"
            spellCheck={false}
            placeholder="이메일 또는 아이디"
            className="field"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            disabled={busy}
            required
          />
          <input
            type="password"
            placeholder="비밀번호"
            className="field"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            disabled={busy}
            required
          />
          <button
            type="submit"
            className="btn btn-big btn-coral"
            disabled={busy}
          >
            {busy ? '잠깐만요…' : '시작하기'}
          </button>
        </form>

        {errorMsg && <p className="subtitle" style={{ color: '#ff6b5b', marginTop: '1rem' }}>{errorMsg}</p>}
        {errorHint && <p style={{ fontSize:'0.75rem', color:'#9aa0a6', marginTop:'0.25rem' }}>{errorHint}</p>}

        <button
          type="button"
          className="btn btn-sky"
          onClick={handleDemoLogin}
          style={{ marginTop: '1rem' }}
        >
          데모로 둘러보기 ✨
        </button>

        <p style={{ fontSize:'0.9rem', color:'#6b7280', marginTop:'1.25rem' }}>
          처음이신가요? <Link to="/signup">회원가입</Link>
        </p>

        {storageBlocked && (
          <p style={{ fontSize:'0.8rem', color:'#9aa0a6', marginTop:'1.25rem', lineHeight:1.5 }}>
            브라우저 저장소가 막혀 있어요. 시크릿 모드를 끄면 로그인이 유지돼요.
          </p>
        )}
      </div>
    </div>
  );
}
