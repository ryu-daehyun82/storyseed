// 프리셋 교훈 12종 — 백엔드 app/schemas/projects.py의 LESSON_TAGS와 반드시 동일해야 한다
// TODO(backend): 자녀 프로필에 기본 교훈 컬럼이 생기면 localStorage 대신 서버 설정으로 이전
import * as safeStorage from './safeStorage';

export interface LessonOption { value: string; emoji: string; }
export interface Lesson { tags: string[]; custom?: string; }

export const MAX_LESSON_TAGS = 3;

export const LESSON_OPTIONS: LessonOption[] = [
  { value: '나눔', emoji: '🤝' },
  { value: '용기', emoji: '🦁' },
  { value: '정직', emoji: '🌟' },
  { value: '배려', emoji: '💗' },
  { value: '인내', emoji: '🌱' },
  { value: '감사', emoji: '🙏' },
  { value: '우정', emoji: '👫' },
  { value: '정리정돈', emoji: '🧹' },
  { value: '안전', emoji: '🚦' },
  { value: '도전', emoji: '🚀' },
  { value: '경청', emoji: '👂' },
  { value: '약속지키기', emoji: '🤞' },
];

export const LESSON_TAGS_KEY = 'ss_lesson_tags';
export const LESSON_CUSTOM_KEY = 'ss_lesson_custom';

export function getDefaultLessonTags(): string[] {
  try {
    const raw = safeStorage.getItem(LESSON_TAGS_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const valid = parsed.filter(
      (item): item is string => typeof item === 'string' && LESSON_OPTIONS.some((opt) => opt.value === item)
    );
    return valid.slice(0, MAX_LESSON_TAGS);
  } catch {
    return [];
  }
}

export function setDefaultLessonTags(tags: string[]): void {
  try {
    safeStorage.setItem(LESSON_TAGS_KEY, JSON.stringify(tags));
  } catch {
    // localStorage 오류 무시
  }
}

export function getDefaultLessonCustom(): string {
  try {
    return safeStorage.getItem(LESSON_CUSTOM_KEY) ?? '';
  } catch {
    return '';
  }
}

export function setDefaultLessonCustom(text: string): void {
  try {
    safeStorage.setItem(LESSON_CUSTOM_KEY, text);
  } catch {
    // localStorage 오류 무시
  }
}

export function toLessonPayload(tags: string[], custom?: string): Lesson | undefined {
  const trimmed = (custom ?? '').trim();
  if (tags.length === 0 && trimmed === '') return undefined;
  return { tags, ...(trimmed ? { custom: trimmed } : {}) };
}
