import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ApiError, setPin, verifyPin } from '../../lib/api';
import { useApp } from '../../lib/store';

export default function PGate() {
  const [pin, setPinValue] = useState('');
  const [pinConfirm, setPinConfirm] = useState('');
  const [mode, setMode] = useState<'verify' | 'setup'>('verify');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { setParentToken } = useApp();
  const navigate = useNavigate();

  const handleVerify = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy || pin.length < 4) return;
    setBusy(true);
    setError(null);
    try {
      const token = await verifyPin(pin);
      setParentToken(token);
      navigate('/parent/children', { replace: true });
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 409) {
          setMode('setup');
          setError(null);
        } else if (err.status === 401) {
          setError('PIN이 올바르지 않아요. 다시 확인해 주세요.');
        } else {
          setError('요청에 실패했어요. 잠시 후 다시 시도해 주세요.');
        }
      } else {
        setError('요청에 실패했어요. 잠시 후 다시 시도해 주세요.');
      }
    } finally {
      setBusy(false);
    }
  };

  const handleSetup = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    if (pin.length < 4 || pin.length > 6) {
      setError('PIN은 4~6자리 숫자여야 해요.');
      return;
    }
    if (pin !== pinConfirm) {
      setError('PIN이 서로 달라요.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await setPin(pin);
      const token = await verifyPin(pin);
      setParentToken(token);
      navigate('/parent/children', { replace: true });
    } catch {
      setError('요청에 실패했어요. 잠시 후 다시 시도해 주세요.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="parent-root">
      <div className="parent-header">
        <span className="parent-brand">StorySeed 부모 포털</span>
        <Link to="/" className="parent-exit">아이 화면으로 ↩</Link>
      </div>
      <div className="parent-card">
        {mode === 'verify' ? (
          <>
            <h1 className="parent-title">부모님 확인</h1>
            <p className="parent-subtitle">자녀 보호 설정을 위해 PIN을 입력해 주세요.</p>
            <form onSubmit={handleVerify}>
              <input
                type="password"
                inputMode="numeric"
                autoComplete="off"
                className="parent-field parent-pin-input"
                value={pin}
                onChange={(e) => setPinValue(e.target.value.replace(/\D/g, ''))}
                maxLength={6}
              />
              {error && <p className="parent-error">{error}</p>}
              <button type="submit" className="parent-btn primary" disabled={busy || pin.length < 4}>
                확인
              </button>
            </form>
            <p className="parent-hint">
              PIN을 아직 설정하지 않았다면 아무 번호나 입력 후 확인을 누르면 설정 화면으로 이동해요.
            </p>
          </>
        ) : (
          <>
            <h1 className="parent-title">PIN 설정</h1>
            <p className="parent-subtitle">부모 포털 보호를 위한 4~6자리 숫자 PIN을 만들어 주세요.</p>
            <form onSubmit={handleSetup}>
              <label className="parent-label">PIN</label>
              <input
                type="password"
                inputMode="numeric"
                autoComplete="off"
                className="parent-field parent-pin-input"
                value={pin}
                onChange={(e) => setPinValue(e.target.value.replace(/\D/g, ''))}
                maxLength={6}
              />
              <label className="parent-label">PIN 확인</label>
              <input
                type="password"
                inputMode="numeric"
                autoComplete="off"
                className="parent-field parent-pin-input"
                value={pinConfirm}
                onChange={(e) => setPinConfirm(e.target.value.replace(/\D/g, ''))}
                maxLength={6}
              />
              {error && <p className="parent-error">{error}</p>}
              <button type="submit" className="parent-btn primary" disabled={busy || !pin || !pinConfirm}>
                설정하고 시작하기
              </button>
            </form>
          </>
        )}
      </div>
    </div>
  );
}
