import { useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import type { ApiError, ChildProfile } from '../../lib/api';
import { getProfile, updateProfile } from '../../lib/api';
import type { ArtworkMode } from '../../lib/api';
import { ARTWORK_MODE_OPTIONS, getDefaultArtworkMode, setDefaultArtworkMode } from '../../lib/artworkMode';
import {
  LESSON_OPTIONS,
  MAX_LESSON_TAGS,
  getDefaultLessonTags,
  setDefaultLessonTags,
  getDefaultLessonCustom,
  setDefaultLessonCustom,
} from '../../lib/lessons';
import { useApp } from '../../lib/store';

const PRESET_GOALS = ['감정표현', '배려', '용기', '호기심', '정리습관', '나눔', '인내심', '정직'];

const VOICE_OPTIONS = [
  { value: 'warm_female', label: '따뜻한 여성', desc: '차분하고 포근한 목소리' },
  { value: 'warm_male', label: '따뜻한 남성', desc: '낮고 편안한 목소리' },
  { value: 'bright_child', label: '밝은 어린이', desc: '생기 있고 친근한 목소리' },
] as const;

export default function P02_Safety() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const { parentToken, isParentActive, setParentToken } = useApp();

  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [savedAt, setSavedAt] = useState<number | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);

  const [safetyLevel, setSafetyLevel] = useState<'strict' | 'standard'>('standard');
  const [goals, setGoals] = useState<string[]>([]);
  const [bannedTopics, setBannedTopics] = useState<string[]>([]);
  const [bannedInput, setBannedInput] = useState('');
  const [approvalMode, setApprovalMode] = useState(true);
  const [voice, setVoice] = useState('warm_female');
  const [artworkMode, setArtworkModeState] = useState<ArtworkMode>(() => getDefaultArtworkMode());
  const [lessonTags, setLessonTags] = useState<string[]>(() => getDefaultLessonTags());
  const [lessonCustom, setLessonCustom] = useState<string>(() => getDefaultLessonCustom());

  useEffect(() => {
    if (!id) return;
    let cancelled = false;
    getProfile(id)
      .then((profile: ChildProfile) => {
        if (cancelled) return;
        setSafetyLevel(profile.safety_level === 'strict' ? 'strict' : 'standard');
        setGoals(profile.education_goals ?? []);
        setBannedTopics(profile.banned_topics ?? []);
        setApprovalMode(profile.approval_mode ?? true);
        setVoice(profile.tts_voice_pref ?? 'warm_female');
        setLoading(false);
      })
      .catch(() => {
        if (!cancelled) {
          setLoadError('설정을 불러오지 못했어요.');
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [id]);

  const toggleGoal = (goal: string) => {
    setGoals((prev) => (prev.includes(goal) ? prev.filter((g) => g !== goal) : [...prev, goal]));
  };

  const commitBanned = () => {
    const raw = bannedInput.trim();
    if (!raw) return;
    const tokens = raw.split(',').map((t) => t.trim()).filter(Boolean);
    if (tokens.length === 0) return;
    const unique = tokens.filter((t) => !bannedTopics.includes(t));
    if (unique.length > 0) {
      setBannedTopics((prev) => [...prev, ...unique]);
    }
    setBannedInput('');
  };

  const handleBannedKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter' || e.key === ',') {
      e.preventDefault();
      commitBanned();
    }
  };

  const removeBanned = (topic: string) => {
    setBannedTopics((prev) => prev.filter((t) => t !== topic));
  };

  const handleSave = async () => {
    if (!id) return;
    if (!parentToken || !isParentActive()) {
      navigate('/parent/gate');
      return;
    }
    setSaving(true);
    setSaveError(null);
    try {
      await updateProfile(
        id,
        {
          safety_level: safetyLevel,
          education_goals: goals,
          banned_topics: bannedTopics,
          approval_mode: approvalMode,
          tts_voice_pref: voice,
        },
        parentToken,
      );
      setSavedAt(Date.now());
    } catch (err) {
      const apiErr = err as ApiError;
      if (apiErr.status === 401) {
        setParentToken(null);
        navigate('/parent/gate');
      } else {
        setSaveError('저장에 실패했어요. 다시 시도해 주세요.');
      }
    } finally {
      setSaving(false);
    }
  };

  if (!id) return null;

  return (
    <div>
      <div className="parent-title">안전 설정</div>
      <div className="parent-subtitle">아이가 만나는 이야기의 안전 기준을 정해요.</div>
      <button className="parent-btn ghost" onClick={() => navigate('/parent/children')} style={{ marginBottom: '16px' }}>
        ← 자녀 목록
      </button>

      {loading ? (
        <div className="parent-hint">불러오는 중...</div>
      ) : loadError ? (
        <div className="parent-error">{loadError}</div>
      ) : (
        <>
          <div className="parent-card">
            <div className="parent-label">안전 수준</div>
            <label className={`parent-radio${safetyLevel === 'strict' ? ' on' : ''}`}>
              <input type="radio" name="safety" checked={safetyLevel === 'strict'} onChange={() => setSafetyLevel('strict')} />
              <div>
                <strong>보수적 (strict)</strong>
                <div className="parent-radio-desc">갈등·위험 요소를 최소화한 가장 순한 이야기만 만들어요.</div>
              </div>
            </label>
            <label className={`parent-radio${safetyLevel === 'standard' ? ' on' : ''}`}>
              <input type="radio" name="safety" checked={safetyLevel === 'standard'} onChange={() => setSafetyLevel('standard')} />
              <div>
                <strong>표준 (standard)</strong>
                <div className="parent-radio-desc">연령에 맞는 가벼운 모험과 갈등 해결을 허용해요.</div>
              </div>
            </label>
          </div>

          <div className="parent-card">
            <div className="parent-label">교육 목표</div>
            <div className="parent-tag-row">
              {PRESET_GOALS.map((goal) => (
                <button
                  key={goal}
                  type="button"
                  className={`parent-tag${goals.includes(goal) ? ' on' : ''}`}
                  onClick={() => toggleGoal(goal)}
                >
                  {goal}
                </button>
              ))}
            </div>
          </div>

          <div className="parent-card">
            <div className="parent-label">금지 소재</div>
            <div className="parent-tag-row">
              {bannedTopics.map((topic) => (
                <button key={topic} type="button" className="parent-tag on" onClick={() => removeBanned(topic)}>
                  {topic} ×
                </button>
              ))}
            </div>
            <input
              className="parent-field"
              value={bannedInput}
              onChange={(e) => setBannedInput(e.target.value)}
              onKeyDown={handleBannedKeyDown}
              onBlur={commitBanned}
              placeholder="예: 귀신, 무기 — 쉼표 또는 Enter로 추가"
            />
          </div>

          <div className="parent-card">
            <div className="parent-toggle-row">
              <div>
                <strong>부모 승인 후 공개</strong>
                <div className="parent-hint">책이 완성되면 부모 확인 후 아이에게 보여요.</div>
              </div>
              <input
                type="checkbox"
                className="parent-switch"
                checked={approvalMode}
                onChange={(e) => setApprovalMode(e.target.checked)}
              />
            </div>
          </div>

          <div className="parent-card">
            <div className="parent-label">이 아이의 기본 교훈</div>
            <div className="parent-hint">고른 교훈은 설교가 아니라 이야기 속 상황으로 자연스럽게 담겨요. (이 기기에만 저장돼요)</div>
            {/* TODO(backend): 자녀 프로필에 기본 교훈 컬럼이 생기면 서버 설정으로 이전 */}
            <div className="parent-tag-row">
              {LESSON_OPTIONS.map((opt) => {
                const on = lessonTags.includes(opt.value);
                const blocked = !on && lessonTags.length >= MAX_LESSON_TAGS;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    className={`parent-tag${on ? ' on' : ''}`}
                    aria-pressed={on}
                    disabled={blocked}
                    style={{ opacity: blocked ? 0.45 : 1 }}
                    onClick={() => {
                      const next = on
                        ? lessonTags.filter((t) => t !== opt.value)
                        : [...lessonTags, opt.value];
                      setLessonTags(next);
                      setDefaultLessonTags(next);
                    }}
                  >
                    {opt.emoji} {opt.value}
                  </button>
                );
              })}
            </div>
            <div className="parent-hint">최대 3개까지 고를 수 있어요.</div>
            <input
              className="parent-field"
              value={lessonCustom}
              maxLength={200}
              onChange={(e) => setLessonCustom(e.target.value)}
              onBlur={() => setDefaultLessonCustom(lessonCustom.trim())}
              placeholder="예: 친구가 속상해할 때 먼저 말 걸어주기 (선택, 200자 이내)"
            />
          </div>

          <div className="parent-card">
            <div className="parent-label">그림 보정 기본값</div>
            <div className="parent-hint">
              아이가 새 이야기를 만들 때 기본으로 쓸 그림 방식이에요. (이 기기에만 저장돼요)
            </div>
            {/* TODO(backend): 자녀 프로필에 artwork_mode 컬럼이 생기면 서버 설정으로 이전 */}
            {ARTWORK_MODE_OPTIONS.map((opt) => (
              <label key={opt.value} className={`parent-radio${artworkMode === opt.value ? ' on' : ''}`}>
                <input
                  type="radio"
                  name="artwork_mode"
                  checked={artworkMode === opt.value}
                  onChange={() => {
                    setArtworkModeState(opt.value);
                    setDefaultArtworkMode(opt.value);
                  }}
                />
                <div>
                  <strong>{opt.emoji} {opt.label}</strong>
                  <div className="parent-radio-desc">{opt.hint}</div>
                </div>
              </label>
            ))}
          </div>

          <div className="parent-card">
            <div className="parent-label">읽어주기 음색</div>
            {VOICE_OPTIONS.map((opt) => (
              <label key={opt.value} className={`parent-radio${voice === opt.value ? ' on' : ''}`}>
                <input type="radio" name="voice" checked={voice === opt.value} onChange={() => setVoice(opt.value)} />
                <div>
                  <strong>{opt.label}</strong>
                  <div className="parent-radio-desc">{opt.desc}</div>
                </div>
              </label>
            ))}
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '12px', marginTop: '16px' }}>
            <button className="parent-btn primary" disabled={saving} onClick={handleSave}>
              저장
            </button>
            {savedAt && <span className="parent-hint">저장되었어요.</span>}
            {saveError && <span className="parent-error">{saveError}</span>}
          </div>
        </>
      )}
    </div>
  );
}
