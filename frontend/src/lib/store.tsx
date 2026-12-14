import type { ReactNode } from 'react';
import { createContext, useContext, useRef, useState } from 'react';
import * as safeStorage from './safeStorage';
import type { Child } from './api';
import type { PageCount } from './pageCount';
import { getToken, setToken as persistToken, clearAuthStorage } from './api';
import { PARENT_GATE_ENABLED } from './config';

export type AgeMode = 'A' | 'B';

export interface Draft {
  projectId?: string;
  jobId?: string;
  imageUrl?: string;
  audioBlob?: Blob;
  noArtwork?: boolean; // 그림 없이 이야기만 모드
  characterIds?: string[]; // 재사용할 캐릭터 (0개 허용 = 새 캐릭터)
  notices?: string[]; // 업로드 중 생긴 안내(길이 추정·글 잘림 등) — 마법 화면에서 표시
  reusedArtworks?: boolean; // 이미 올린 그림을 재사용해 만든 프로젝트 — 그림 업로드 단계를 건너뛴다
  targetPageCount?: PageCount; // 이번 책 페이지 수 12/16/20
}

export interface AppState {
  token: string | null;
  setAuthToken: (t: string | null) => void;
  currentChild: Child | null;
  setCurrentChild: (c: Child | null) => void;
  ageMode: AgeMode;
  setAgeMode: (m: AgeMode) => void;
  draft: Draft;
  updateDraft: (patch: Partial<Draft>) => void;
  resetDraft: () => void;
  // Parent portal: memory-only parent_full token (NOT localStorage), 15-min expiry
  parentToken: string | null;
  setParentToken: (t: string | null) => void;
  isParentActive: () => boolean;
  logout: () => void;
}

// 새로고침해도 생성 중이던 잡을 잃지 않도록 draft를 저장한다.
// Blob(audioBlob)·blob: URL(imageUrl)은 직렬화 불가이므로 저장 대상에서 제외.
const DRAFT_KEY = 'ss_draft';

function loadDraft(): Draft {
  try {
    const stored = safeStorage.getItem(DRAFT_KEY);
    if (!stored) return {};
    return JSON.parse(stored) as Draft;
  } catch {
    return {};
  }
}

function persistDraft(draft: Draft): void {
  const { projectId, jobId, noArtwork, characterIds, notices, reusedArtworks, targetPageCount } = draft;
  if (!projectId && !jobId && !noArtwork && !characterIds?.length && !notices?.length && !reusedArtworks) {
    safeStorage.removeItem(DRAFT_KEY);
    return;
  }
  const toPersist: Record<string, unknown> = {};
  if (projectId) toPersist.projectId = projectId;
  if (jobId) toPersist.jobId = jobId;
  if (noArtwork) toPersist.noArtwork = noArtwork;
  if (reusedArtworks) toPersist.reusedArtworks = reusedArtworks;
  if (characterIds?.length) toPersist.characterIds = characterIds;
  if (notices?.length) toPersist.notices = notices;
  if (targetPageCount) toPersist.targetPageCount = targetPageCount;
  safeStorage.setItem(DRAFT_KEY, JSON.stringify(toPersist));
}

const AppContext = createContext<AppState | null>(null);

export function AppProvider({ children }: { children: ReactNode }): ReactNode {
  // 새로고침·딥링크에서도 자녀/연령모드 유지 (localStorage 동기화)
  const [token, setToken] = useState<string | null>(getToken());
  const [currentChild, _setCurrentChild] = useState<Child | null>(() => {
    try {
      const raw = safeStorage.getItem('ss_child');
      return raw ? (JSON.parse(raw) as Child) : null;
    } catch {
      return null;
    }
  });
  const [ageMode, _setAgeMode] = useState<AgeMode>(() => {
    try {
      const raw = safeStorage.getItem('ss_age_mode');
      return raw === 'B' || raw === 'A' ? (raw as AgeMode) : 'B';
    } catch {
      return 'B';
    }
  });

  const setCurrentChild = (child: Child | null) => {
    _setCurrentChild(child);
    if (child) {
      safeStorage.setItem('ss_child', JSON.stringify(child));
    } else {
      safeStorage.removeItem('ss_child');
    }
  };

  const setAgeMode = (mode: AgeMode) => {
    _setAgeMode(mode);
    safeStorage.setItem('ss_age_mode', mode);
  };
  const [draft, setDraft] = useState<Draft>(loadDraft);
  // Parent token expiry (ms timestamp); mirrors backend 15-min parent_full token lifetime
  const expiresAtRef = useRef<number>(0);
  const [parentToken, setParentTokenState] = useState<string | null>(null);

  const setAuthToken = (t: string | null): void => {
    persistToken(t);
    setToken(t);
  };

  const updateDraft = (patch: Partial<Draft>): void => {
    setDraft((prev) => {
      const updated = { ...prev, ...patch };
      persistDraft(updated);
      return updated;
    });
  };

  const resetDraft = (): void => {
    setDraft({});
    safeStorage.removeItem(DRAFT_KEY);
  };

  const logout = (): void => {
    clearAuthStorage();
    setToken(null);
    setParentTokenState(null);
    expiresAtRef.current = 0;
    setCurrentChild(null);
    setDraft({});
    safeStorage.removeItem(DRAFT_KEY);
    window.location.assign('/login');
  };

  const setParentToken = (t: string | null): void => {
    if (t === null) {
      expiresAtRef.current = 0;
      setParentTokenState(null);
    } else {
      expiresAtRef.current = Date.now() + 14 * 60 * 1000; // 1-min safety margin vs 15-min backend expiry
      setParentTokenState(t);
    }
  };

  const isParentActive = (): boolean => {
    if (!PARENT_GATE_ENABLED) {
      return token !== null;
    }
    return parentToken !== null && Date.now() < expiresAtRef.current;
  };

  // 게이트 개방 시 로그인 토큰을 부모 토큰으로 사용 (PIN 토큰이 있으면 그것을 우선)
  const exposedParentToken = !PARENT_GATE_ENABLED ? (parentToken ?? token) : parentToken;

  const state: AppState = {
    token,
    setAuthToken,
    currentChild,
    setCurrentChild,
    ageMode,
    setAgeMode,
    draft,
    updateDraft,
    resetDraft,
    parentToken: exposedParentToken,
    setParentToken,
    isParentActive,
    logout,
  };

  return (
    <AppContext.Provider value={state}>
      {children}
    </AppContext.Provider>
  );
}

export function useApp(): AppState {
  const context = useContext(AppContext);
  if (context === null) {
    throw new Error('useApp must be used within AppProvider');
  }
  return context;
}
