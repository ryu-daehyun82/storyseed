// 책 페이지 수 선택지. 백엔드 app/schemas/projects.py의 ALLOWED_PAGE_COUNTS와 반드시 동일해야 한다.
// 실측(AI Hub 실제 출간 그림책 689권): 12~15쪽 0권 / 16~19쪽 50.5% / 20~23쪽 29.8%
// → 16·20 두 값이 실제 그림책의 대부분을 덮는다. 기본값 12는 기존 동작·비용 보존을 위해 유지한다.
import * as safeStorage from './safeStorage';

export type PageCount = 12 | 16 | 20;
export const PAGE_COUNT_KEY = 'ss_page_count';
export const DEFAULT_PAGE_COUNT: PageCount = 12;

export const PAGE_COUNT_OPTIONS: { value: PageCount; label: string; emoji: string; hint: string }[] = [
  {
    value: 12,
    label: '짧게',
    emoji: '🌱',
    hint: '금방 만들어져요 (12쪽)',
  },
  {
    value: 16,
    label: '보통',
    emoji: '🌳',
    hint: '진짜 그림책만큼 (16쪽) — 조금 더 걸려요',
  },
  {
    value: 20,
    label: '길게',
    emoji: '🏰',
    hint: '이야기가 넉넉해요 (20쪽) — 오래 걸려요',
  },
];

export function isPageCount(v: unknown): v is PageCount {
  return v === 12 || v === 16 || v === 20;
}

export function getDefaultPageCount(): PageCount {
  try {
    const stored = safeStorage.getItem(PAGE_COUNT_KEY);
    const num = Number(stored);
    if (isPageCount(num)) {
      return num;
    }
  } catch {
    // ignore errors
  }
  return DEFAULT_PAGE_COUNT;
}

export function setDefaultPageCount(n: PageCount): void {
  try {
    safeStorage.setItem(PAGE_COUNT_KEY, String(n));
  } catch {
    // ignore failures
  }
}

export function pageCountNotice(n: PageCount): string {
  if (n === 12) return '';
  if (n === 16) return '쪽이 많아서 조금 더 오래 걸려요 ⏳';
  return '쪽이 많아서 오래 걸려요. 조금만 기다려 주세요 ⏳';
}
