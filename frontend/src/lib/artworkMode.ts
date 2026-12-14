// TODO(backend): 자녀 프로필에 artwork_mode 기본값 컬럼이 생기면 localStorage 대신 서버 설정으로 이전
import * as safeStorage from './safeStorage';
import type { ArtworkMode } from './api'; // 'preserve' | 'enhance' | 'both'

export const ARTWORK_MODE_KEY = 'ss_artwork_mode';

export const ARTWORK_MODE_OPTIONS: { value: ArtworkMode; label: string; emoji: string; hint: string }[] = [
  {
    value: 'preserve',
    label: '그림 그대로',
    emoji: '🖍️',
    hint: '내가 그린 그림 그대로 책에 담아요',
  },
  {
    value: 'enhance',
    label: '다듬은 그림',
    emoji: '✨',
    hint: '동화책 그림처럼 예쁘게 다듬어요',
  },
  {
    value: 'both',
    label: '둘 다',
    emoji: '🪄',
    hint: '그대로도 넣고, 다듬은 그림도 함께 써요',
  },
];

export function getDefaultArtworkMode(): ArtworkMode {
  try {
    const stored = safeStorage.getItem(ARTWORK_MODE_KEY);
    if (stored === 'preserve' || stored === 'enhance' || stored === 'both') {
      return stored;
    }
    return 'both';
  } catch {
    return 'both';
  }
}

export function setDefaultArtworkMode(mode: ArtworkMode): void {
  try {
    safeStorage.setItem(ARTWORK_MODE_KEY, mode);
  } catch {
    // ignore failures
  }
}
