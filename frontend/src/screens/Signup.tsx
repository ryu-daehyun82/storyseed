import { useState } from 'react';
import { useNavigate, Link } from 'react-router-dom';
import type { ChangeEvent, FormEvent } from 'react';
import { signup, SignupError } from '../lib/api';
import { useApp } from '../lib/store';

export default function Signup() {
  const navigate = useNavigate();
  const { setAuthToken } = useApp();

  const [form, setForm] = useState({
    name: '',
    phone: '',
    email: '',
    username: '',
    password: '',
    password_confirm: '',
  });

  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [consentChild, setConsentChild] = useState(false);
  const [consentMarketing, setConsentMarketing] = useState(false);

  const errorStyle = { fontSize: '0.75rem', color: '#ff6b5b', marginTop: '4px', textAlign: 'left' as const };
  const labelStyle = {
    display: 'block',
    textAlign: 'left' as const,
    fontSize: '0.85rem',
    color: '#6b7280',
    marginBottom: '4px',
  };
  const checkboxLabelStyle = {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
    minHeight: '44px',
    cursor: 'pointer',
    textAlign: 'left' as const,
    fontSize: '0.9rem',
  };

  const handleChange = (key: keyof typeof form) => (e: ChangeEvent<HTMLInputElement>) => {
    setForm((prev) => ({ ...prev, [key]: e.target.value }));
  };

  const validate = (): Record<string, string> => {
    const errs: Record<string, string> = {};

    if (!form.name.trim()) {
      errs.name = '필수 항목이에요';
    }

    if (!form.phone.trim()) {
      errs.phone = '필수 항목이에요';
    } else if (!/^[0-9-]{9,20}$/.test(form.phone)) {
      errs.phone = '숫자와 하이픈만 9~20자로 입력해 주세요';
    }

    if (!form.email.trim()) {
      errs.email = '필수 항목이에요';
    } else if (!form.email.includes('@')) {
      errs.email = '이메일 형식이 아니에요';
    }

    if (!form.username.trim()) {
      errs.username = '필수 항목이에요';
    } else if (!/^[a-z0-9_]{4,20}$/.test(form.username)) {
      errs.username = '영문 소문자·숫자·밑줄 4~20자로 입력해 주세요';
    }

    if (!form.password.trim()) {
      errs.password = '필수 항목이에요';
    } else if (form.password.length < 8) {
      errs.password = '8자 이상으로 만들어 주세요';
    }

    if (!form.password_confirm.trim()) {
      errs.password_confirm = '필수 항목이에요';
    } else if (form.password !== form.password_confirm) {
      errs.password_confirm = '비밀번호가 서로 달라요';
    }

    if (!consentChild) {
      errs.consent = '동의가 필요해요';
    }

    return errs;
  };

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();

    const errs = validate();
    setErrors(errs);

    if (Object.keys(errs).length > 0) {
      return;
    }

    setBusy(true);

    try {
      const res = await signup({
        ...form,
        consent_child_data: consentChild,
        consent_marketing: consentMarketing,
      });

      setAuthToken(res.access_token);
      navigate('/children');
    } catch (err: unknown) {
      if (err instanceof SignupError) {
        const detail = err.detail;

        if (err.status === 409 && detail.includes('아이디')) {
          setErrors((prev) => ({ ...prev, username: detail }));
        } else if (err.status === 409 && detail.includes('이메일')) {
          setErrors((prev) => ({ ...prev, email: detail }));
        } else if (detail.includes('비밀번호')) {
          setErrors((prev) => ({ ...prev, password_confirm: detail }));
        } else if (detail.includes('전화')) {
          setErrors((prev) => ({ ...prev, phone: detail }));
        } else if (detail.includes('동의')) {
          setErrors((prev) => ({ ...prev, consent: detail }));
        } else {
          setErrors((prev) => ({ ...prev, form: detail }));
        }
      } else {
        setErrors((prev) => ({
          ...prev,
          form: '잠시 문제가 생겼어요. 다시 시도해 주세요',
        }));
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="screen">
      <div className="screen-center fade-in">
        <div style={{ fontSize: '3rem', marginBottom: '0.5rem' }}>🌱</div>
        <h1 className="title">회원가입</h1>
        <p className="subtitle">테스터로 참여해 주셔서 고마워요</p>

        <form
          onSubmit={handleSubmit}
          style={{
            display: 'flex',
            flexDirection: 'column',
            gap: '14px',
            width: '100%',
            marginTop: '1rem',
          }}
        >
          <div>
            <label style={labelStyle}>이름</label>
            <input
              className="field"
              type="text"
              autoComplete="name"
              autoCorrect="off"
              spellCheck={false}
              value={form.name}
              onChange={handleChange('name')}
              disabled={busy}
            />
            {errors.name && <p style={errorStyle}>{errors.name}</p>}
          </div>

          <div>
            <label style={labelStyle}>전화번호</label>
            <input
              className="field"
              type="tel"
              inputMode="tel"
              autoComplete="tel"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              placeholder="010-1234-5678"
              value={form.phone}
              onChange={handleChange('phone')}
              disabled={busy}
            />
            {errors.phone && <p style={errorStyle}>{errors.phone}</p>}
          </div>

          <div>
            <label style={labelStyle}>이메일</label>
            <input
              className="field"
              type="email"
              inputMode="email"
              autoComplete="email"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              value={form.email}
              onChange={handleChange('email')}
              disabled={busy}
            />
            {errors.email && <p style={errorStyle}>{errors.email}</p>}
          </div>

          <div>
            <label style={labelStyle}>아이디</label>
            <input
              className="field"
              type="text"
              autoComplete="username"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              placeholder="영문 소문자·숫자·밑줄 4~20자"
              value={form.username}
              onChange={handleChange('username')}
              disabled={busy}
            />
            {errors.username && <p style={errorStyle}>{errors.username}</p>}
          </div>

          <div>
            <label style={labelStyle}>비밀번호</label>
            <input
              className="field"
              type="password"
              autoComplete="new-password"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              placeholder="8자 이상"
              value={form.password}
              onChange={handleChange('password')}
              disabled={busy}
            />
            {errors.password && <p style={errorStyle}>{errors.password}</p>}
          </div>

          <div>
            <label style={labelStyle}>비밀번호 확인</label>
            <input
              className="field"
              type="password"
              autoComplete="new-password"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              value={form.password_confirm}
              onChange={handleChange('password_confirm')}
              disabled={busy}
            />
            {errors.password_confirm && <p style={errorStyle}>{errors.password_confirm}</p>}
          </div>

          <label style={checkboxLabelStyle}>
            <input
              type="checkbox"
              checked={consentChild}
              onChange={(e: ChangeEvent<HTMLInputElement>) => setConsentChild(e.target.checked)}
              disabled={busy}
              style={{ width: '22px', height: '22px', flexShrink: 0 }}
            />
            [필수] 아이 그림·음성 등 창작 데이터 처리에 동의합니다
          </label>
          {errors.consent && <p style={errorStyle}>{errors.consent}</p>}

          <label style={checkboxLabelStyle}>
            <input
              type="checkbox"
              checked={consentMarketing}
              onChange={(e: ChangeEvent<HTMLInputElement>) => setConsentMarketing(e.target.checked)}
              disabled={busy}
              style={{ width: '22px', height: '22px', flexShrink: 0 }}
            />
            [선택] 테스트 관련 안내를 받아볼게요
          </label>

          {errors.form && <p style={errorStyle}>{errors.form}</p>}

          <button
            className="btn btn-big btn-coral"
            type="submit"
            disabled={busy || !consentChild}
            style={{ opacity: busy || !consentChild ? 0.5 : 1 }}
          >
            {busy ? '가입 중이에요…' : '가입하기'}
          </button>
        </form>

        <p style={{ fontSize: '0.8rem', color: '#9aa0a6', marginTop: '1rem', lineHeight: 1.5 }}>
          테스트용 서비스입니다.
        </p>

        <p style={{ fontSize: '0.9rem', marginTop: '0.75rem' }}>
          이미 계정이 있나요? <Link to="/login">로그인</Link>
        </p>
      </div>
    </div>
  );
}
