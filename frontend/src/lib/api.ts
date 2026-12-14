// TODO: book list / book pages APIs pending (later tasks) — viewer/bookshelf use src/lib/mockBook.ts for now

import * as safeStorage from './safeStorage';
import { MOCK_OUTLINE } from './mockOutline';
import type { Intervention, OutlineResponse } from './mockOutline';

const TOKEN_KEY = 'ss_token';

export function getToken(): string | null {
  return safeStorage.getItem(TOKEN_KEY);
}

export function clearAuthStorage(): void {
  safeStorage.removeItem(TOKEN_KEY);
}

export function setToken(t: string | null): void {
  if (t === null) {
    safeStorage.removeItem(TOKEN_KEY);
  } else {
    safeStorage.setItem(TOKEN_KEY, t);
  }
}

export interface Child {
  id: number;
  nickname: string;
  birth_year_month: string;
  avatar_key: string;
  reading_level: string;
}

export interface Job {
  id: string;
  status: string;
  book_id?: string | null;
}

// dev 서버 --reload 재시작 창(502/503/504) 대응용 자동 재시도
const RETRYABLE_STATUS = new Set([502, 503, 504]);
const RETRY_DELAYS = [800, 1600];
const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getToken();
  const headers = new Headers(init?.headers ?? {});

  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }

  let response: Response;
  for (let attempt = 0; ; attempt++) {
    try {
      response = await fetch(path, { ...init, headers });
    } catch (err) {
      // 네트워크 예외도 재시도 대상 — FormData/Blob body는 재전송 가능
      if (attempt < RETRY_DELAYS.length) {
        await sleep(RETRY_DELAYS[attempt]);
        continue;
      }
      throw err;
    }
    // 502/503/504만 재시도, 401·409·422 등은 즉시 처리
    if (RETRYABLE_STATUS.has(response.status) && attempt < RETRY_DELAYS.length) {
      await sleep(RETRY_DELAYS[attempt]);
      continue;
    }
    break;
  }

  if (response.status === 401) {
    setToken(null);
    window.location.assign('/login');
    throw new Error('unauthorized');
  }

  if (!response.ok) {
    throw new ApiError(response.status);
  }

  if (response.status === 204 || response.headers.get('content-length') === '0') {
    return undefined as unknown as T;
  }

  return response.json() as Promise<T>;
}

export async function login(
  email: string,
  password: string
): Promise<{ access_token: string }> {
  const result = await request<{ access_token: string }>('/api/v1/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password }),
  });

  setToken(result.access_token);
  return result;
}

export function me(): Promise<{ id: number; email: string }> {
  return request<{ id: number; email: string }>('/api/v1/auth/me');
}

export function getChildren(): Promise<Child[]> {
  return request<Child[]>('/api/v1/children');
}

// TODO(character-reuse): 백엔드 options 반영 필요 (현재 백엔드는 추가 필드를 무시함)
export async function createProject(childId: ChildId, titleHint?: string, options?: Record<string, unknown>): Promise<{ id: string }> {
  return request<{ id: string }>(`/api/v1/children/${childId}/projects/`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title_hint: titleHint ?? null, ...(options ?? {}) }),
  });
}

export async function uploadArtwork(
  projectId: string,
  file: File
): Promise<{ id: string }> {
  const formData = new FormData();
  formData.append('file', file);

  return request<{ id: string }>(
    `/api/v1/projects/${projectId}/artworks`,
    {
      method: 'POST',
      body: formData,
    }
  );
}

export interface ArtworkDto {
  id: string;
  project_id: string;
  child_id: string;
  width: number | null;
  height: number | null;
  content_hash: string;
  order: number | null;
  thumb_url: string | null;
  original_url: string | null;
  enhanced_url: string | null;
}

export async function uploadArtworks(
  projectId: string,
  files: File[]
): Promise<ArtworkDto[]> {
  const formData = new FormData();
  files.forEach((file) => {
    formData.append('files', file);
  });

  return request<ArtworkDto[]>(
    `/api/v1/projects/${projectId}/artworks/`,
    {
      method: 'POST',
      body: formData,
    }
  );
}

// --- 원화 보정(비교/모드) APIs ---
export type ArtworkMode = 'preserve' | 'enhance' | 'both';

export interface ArtworkCompareDto {
  original_url: string | null;
  enhanced_url: string | null;
  status: 'ready' | 'pending';
}

export interface ProjectDto {
  id: string;
  child_id: string;
  title_hint: string | null;
  status: string;
  target_page_count: number | null;
  created_at: string | null;
  artwork_mode: ArtworkMode | null;
  lesson: { tags: string[]; custom?: string } | null;
}

export function listArtworks(projectId: string): Promise<ArtworkDto[]> {
  return request<ArtworkDto[]>(`/api/v1/projects/${projectId}/artworks/`);
}

export function getArtworkCompare(projectId: string, artworkId: string): Promise<ArtworkCompareDto> {
  return request<ArtworkCompareDto>(`/api/v1/projects/${projectId}/artworks/${artworkId}/compare`);
}

export function listProjects(childId: ChildId): Promise<ProjectDto[]> {
  return request<ProjectDto[]>(`/api/v1/children/${childId}/projects/`);
}

export interface ProjectFromArtworksResult {
  id: string;
  artwork_count: number;
}

export interface ProjectFromArtworksPayload {
  artwork_ids: string[];
  title_hint?: string | null;
  artwork_mode?: ArtworkMode | null;
  lesson?: { tags: string[]; custom?: string } | null;
  target_page_count?: number | null; // 책 페이지 수 12/16/20
}

// 이미 올린 원화를 골라 새 이야기(프로젝트)를 만든다 — 원본은 그대로 두고 새 프로젝트로 복제 참조된다
export function createProjectFromArtworks(
  childId: ChildId,
  payload: ProjectFromArtworksPayload
): Promise<ProjectFromArtworksResult> {
  return request<ProjectFromArtworksResult>(`/api/v1/children/${childId}/projects/from-artworks`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export function updateProjectArtworkMode(projectId: string, mode: ArtworkMode): Promise<ProjectDto> {
  return request<ProjectDto>(
    `/api/v1/projects/${projectId}`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ artwork_mode: mode }),
    }
  );
}

export async function uploadVoice(
  projectId: string,
  blob: Blob,
  durationSeconds: number
): Promise<{ id: string }> {
  const formData = new FormData();
  formData.append('file', blob, 'voice.webm');
  formData.append('duration_seconds', String(Math.max(1, Math.round(durationSeconds))));

  return request<{ id: string }>(`/api/v1/projects/${projectId}/voice-notes/`, {
    method: 'POST',
    body: formData,
  });
}

export type StoryTextBy = 'child' | 'parent';

export interface VoiceNoteDto {
  id: string;
  project_id: string;
  duration_seconds: number;
  transcript: string | null;
}

export async function uploadStoryText(
  projectId: string,
  text: string,
  by: StoryTextBy = 'child'
): Promise<VoiceNoteDto> {
  return request<VoiceNoteDto>(`/api/v1/projects/${projectId}/voice-notes/text`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text, by }),
  });
}

export interface VoiceNoteUploadDto extends VoiceNoteDto {
  duration_estimated: boolean;
}

export interface VoiceNoteTextFileDto extends VoiceNoteDto {
  truncated: boolean;
}

// 기기에 저장된 소리 파일(mp3/m4a/wav/webm/mp4)을 업로드한다.
// durationSeconds 를 못 구하면 필드를 아예 보내지 않고 서버 추정에 맡긴다.
export async function uploadVoiceFile(
  projectId: string,
  file: File,
  durationSeconds?: number
): Promise<VoiceNoteUploadDto> {
  const formData = new FormData();
  formData.append('file', file);

  if (typeof durationSeconds === 'number' && Number.isFinite(durationSeconds) && durationSeconds > 0) {
    formData.append('duration_seconds', String(Math.max(1, Math.round(durationSeconds))));
  }

  return request<VoiceNoteUploadDto>(`/api/v1/projects/${projectId}/voice-notes/`, {
    method: 'POST',
    body: formData,
  });
}

// 기기에 저장된 글 파일(.txt/.md)을 업로드한다. 응답 truncated 로 잘림 여부를 알려준다.
export async function uploadTextFile(
  projectId: string,
  file: File,
  by: StoryTextBy
): Promise<VoiceNoteTextFileDto> {
  const formData = new FormData();
  formData.append('file', file);
  formData.append('by', by);

  return request<VoiceNoteTextFileDto>(`/api/v1/projects/${projectId}/voice-notes/text-file`, {
    method: 'POST',
    body: formData,
  });
}

export function createJob(projectId: string): Promise<Job> {
  return request<Job>(`/api/v1/projects/${projectId}/jobs`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
  });
}

export function getJob(jobId: string): Promise<Job> {
  return request<Job>(`/api/v1/jobs/${jobId}`);
}

export function jobWsUrl(jobId: string): string {
  const protocol = location.protocol === 'https:' ? 'wss' : 'ws';
  const token = getToken() ?? '';
  return `${protocol}://${location.host}/ws/jobs/${jobId}?token=${encodeURIComponent(token)}`;
}

// --- Parent portal APIs (task 16 stage 1) ---

export class ApiError extends Error {
  status: number;
  constructor(status: number) {
    super(`HTTP ${status}`);
    this.status = status;
  }
}

async function rawRequest<T>(path: string, init?: RequestInit, tokenOverride?: string): Promise<T> {
  const token = tokenOverride ?? getToken();
  const headers = new Headers(init?.headers ?? {});

  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }

  const response = await fetch(path, {
    ...init,
    headers,
  });

  if (!response.ok) {
    throw new ApiError(response.status);
  }

  if (response.status === 204 || response.headers.get('content-length') === '0') {
    return undefined as unknown as T;
  }

  return response.json() as Promise<T>;
}

// rawRequest와 동일하지만 응답 헤더도 함께 돌려준다(X-Total-Count / X-Has-More 페이징용).
async function rawRequestWithHeaders<T>(
  path: string,
  init?: RequestInit,
  tokenOverride?: string,
): Promise<{ data: T; headers: Headers }> {
  const token = tokenOverride ?? getToken();
  const headers = new Headers(init?.headers ?? {});

  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }

  const response = await fetch(path, { ...init, headers });

  if (!response.ok) {
    throw new ApiError(response.status);
  }

  if (response.status === 204 || response.headers.get('content-length') === '0') {
    return { data: undefined as unknown as T, headers: response.headers };
  }

  const data = (await response.json()) as T;
  return { data, headers: response.headers };
}

export interface ChildProfile {
  education_goals: string[] | null;
  safety_level: 'strict' | 'standard' | null;
  banned_topics: string[] | null;
  approval_mode: boolean | null;
  tts_voice_pref: string | null;
  language: string | null;
}

export interface BibleCharacter {
  id: string;
  name: string;
  kind: string | null;
  immutable: Record<string, unknown>;
  mutable: Record<string, unknown>;
  status: string;
  origin?: string | null;
  ref_image_urls: string[];
}

export interface Bible {
  child_id: string;
  version: number;
  style_profile: Record<string, unknown>;
  tone_profile: Record<string, unknown>;
  characters: BibleCharacter[];
}

export interface Series {
  id: string;
  title: string;
  description: string | null;
  book_count: number;
}

export type ChildId = string | number; // backend ids are UUID strings; legacy Child.id typed number

export function setPin(pin: string): Promise<void> {
  return rawRequest<void>('/api/v1/auth/pin', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ pin }),
  });
}

export async function verifyPin(pin: string): Promise<string> {
  const result = await rawRequest<{ access_token: string; scope: string }>('/api/v1/auth/pin/verify', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ pin }),
  });
  return result.access_token;
}

export function getProfile(childId: ChildId): Promise<ChildProfile> {
  return request<ChildProfile>(`/api/v1/children/${childId}/profile`);
}

export function updateProfile(childId: ChildId, patch: Partial<ChildProfile>, parentToken: string): Promise<ChildProfile> {
  return rawRequest<ChildProfile>(
    `/api/v1/children/${childId}/profile`,
    {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    },
    parentToken
  );
}

export function getBible(childId: ChildId): Promise<Bible> {
  return request<Bible>(`/api/v1/children/${childId}/bible/`);
}

export function retireCharacter(childId: ChildId, characterId: string, parentToken: string): Promise<void> {
  return rawRequest<void>(
    `/api/v1/children/${childId}/bible/characters/${characterId}`,
    {
      method: 'DELETE',
    },
    parentToken
  );
}

export interface CharacterCanonResponse extends BibleCharacter {
  snapshot_version: number | null;
}

export interface CharacterImagesResponse {
  id: string;
  ref_image_urls: string[];
  ref_image_count: number;
}

export interface ReusableCharacter {
  id: string;
  name: string;
  kind: string | null;
  immutable: Record<string, unknown>;
  mutable: Record<string, unknown>;
  ref_image_urls: string[];
  used_in_books: number;
  last_used_at: string | null;
}

export function createCharacter(
  childId: ChildId,
  data: { name: string; kind?: string | null; immutable?: Record<string, unknown>; mutable?: Record<string, unknown> }
): Promise<BibleCharacter> {
  return request<BibleCharacter>(`/api/v1/children/${childId}/bible/characters`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
}

export function updateCharacterMutable(
  childId: ChildId,
  characterId: string,
  mutable: Record<string, unknown>
): Promise<BibleCharacter> {
  return request<BibleCharacter>(`/api/v1/children/${childId}/bible/characters/${characterId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mutable }),
  });
}

export function updateCharacterCanon(
  childId: ChildId,
  characterId: string,
  patch: { immutable?: Record<string, unknown>; mutable?: Record<string, unknown>; name?: string; kind?: string | null },
  parentToken: string
): Promise<CharacterCanonResponse> {
  return rawRequest<CharacterCanonResponse>(
    `/api/v1/children/${childId}/bible/characters/${characterId}/canon`,
    {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    },
    parentToken
  );
}

export function uploadCharacterImages(
  childId: ChildId,
  characterId: string,
  files: File[]
): Promise<CharacterImagesResponse> {
  const formData = new FormData();
  files.forEach((f) => formData.append('files', f));
  return rawRequest<CharacterImagesResponse>(
    `/api/v1/children/${childId}/bible/characters/${characterId}/images`,
    {
      method: 'POST',
      body: formData,
    }
  );
}

export function deleteCharacterImage(
  childId: ChildId,
  characterId: string,
  index: number,
  parentToken: string
): Promise<CharacterImagesResponse> {
  return rawRequest<CharacterImagesResponse>(
    `/api/v1/children/${childId}/bible/characters/${characterId}/images/${index}`,
    {
      method: 'DELETE',
    },
    parentToken
  );
}

export async function listReusableCharacters(childId: ChildId): Promise<ReusableCharacter[]> {
  const result = await request<{ characters: ReusableCharacter[] }>(`/api/v1/children/${childId}/characters`);
  return result.characters ?? [];
}

export function getSeries(childId: ChildId): Promise<Series[]> {
  return request<Series[]>(`/api/v1/children/${childId}/series/`);
}

export function createChild(data: { nickname: string; birth_year_month: string; avatar_key?: string }): Promise<Child> {
  return request<Child>('/api/v1/children', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
}

export function updateChild(childId: ChildId, patch: { nickname?: string; birth_year_month?: string; avatar_key?: string }): Promise<Child> {
  return request<Child>(`/api/v1/children/${childId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  });
}

// TODO(credits): backend credits API not implemented — UI shows fixed trial badge

// --- Book APIs (task 16 stage 2) ---
export interface BookSummary {
  id: string;
  title: string;
  cover_url: string;
  cover_thumb_url: string | null; // null이면 cover_url로 폴백(썸네일 이전에 만든 기존 책)
  status: string;
  page_count: number;
  created_at: string;
  seq: number;
}

export interface BookPageDto {
  page_no: number;
  text: string;
  image_url: string | null;
  thumb_url: string | null; // null이면 image_url로 폴백(썸네일이 없는 기존 700행)
  audio_url: string | null;
}

export interface BookListPage {
  items: BookSummary[];
  total: number;
  hasMore: boolean;
}

export interface BookDetail {
  id: string;
  title: string;
  status: string;
  page_count: number;
  created_at: string;
  seq: number;
  pages: BookPageDto[];
}

export interface ExportResult {
  id: string;
  status: string;
  download_url: string;
}

// @deprecated 페이징이 없는 전량 조회. 새 코드는 listBooksPage를 사용하세요.
export function listBooks(childId: ChildId, parentToken?: string): Promise<BookSummary[]> {
  // 부모 화면에서만 ?parent_view=1 — 아이 책장은 인자 없이 호출해 published만 본다.
  const url = parentToken
    ? `/api/v1/children/${childId}/books?parent_view=1`
    : `/api/v1/children/${childId}/books`;
  return rawRequest<BookSummary[]>(url, undefined, parentToken);
}

export async function listBooksPage(
  childId: ChildId,
  opts?: { limit?: number; offset?: number; parentToken?: string },
): Promise<BookListPage> {
  const limit = opts?.limit ?? 20;
  const offset = opts?.offset ?? 0;
  const params = new URLSearchParams();
  params.set('limit', String(limit));
  params.set('offset', String(offset));
  // 부모 화면에서만 parent_view=1 — 아이 책장은 published만 본다.
  if (opts?.parentToken) params.set('parent_view', '1');

  const url = `/api/v1/children/${childId}/books?${params.toString()}`;
  const { data, headers } = await rawRequestWithHeaders<BookSummary[]>(url, undefined, opts?.parentToken);
  const items = data ?? [];

  const totalNum = Number(headers.get('X-Total-Count') ?? NaN);
  const total = Number.isFinite(totalNum) ? totalNum : offset + items.length;

  // X-Has-More 헤더가 없는 구버전 백엔드 대비 폴백: 요청한 만큼 꽉 찼으면 더 있다고 본다.
  const hasMoreHeader = headers.get('X-Has-More');
  const hasMore = hasMoreHeader === null ? items.length === limit : hasMoreHeader === 'true';

  return { items, total, hasMore };
}

export function getBook(bookId: string): Promise<BookDetail> {
  // rawRequest는 401을 그냥 던져서 useBook이 목업으로 폴백해버린다(만료 토큰 = 색깔 3장짜리 가짜 책).
  // request는 401에서 토큰을 비우고 /login으로 보낸다.
  return request<BookDetail>(`/api/v1/books/${bookId}`);
}

export function approveBook(bookId: string, parentToken: string): Promise<BookSummary> {
  return rawRequest<BookSummary>(`/api/v1/books/${bookId}/approve`, { method: 'POST' }, parentToken);
}

export function exportPdf(bookId: string): Promise<ExportResult> {
  return rawRequest<ExportResult>(`/api/v1/books/${bookId}/exports/pdf`, { method: 'POST' });
}

export function shareBook(bookId: string, parentToken: string): Promise<{ share_url: string }> {
  return rawRequest<{ share_url: string }>(`/api/v1/books/${bookId}/share`, { method: 'POST' }, parentToken);
}

export function getGiftBook(token: string): Promise<BookDetail> {
  return rawRequest<BookDetail>(`/gift/${encodeURIComponent(token)}`, undefined, '');
}

export async function demoLogin(): Promise<{ access_token: string }> {
  return request('/api/v1/auth/demo', {
    method: 'POST',
  });
}

export interface SignupPayload {
  name: string;
  phone: string;
  email: string;
  username: string;
  password: string;
  password_confirm: string;
  consent_child_data: boolean;
  consent_marketing: boolean;
}

export interface SignupResult {
  id: string;
  email: string;
  display_name: string;
  role: string | null;
  username: string | null;
  phone: string | null;
  access_token: string;
  token_type: string;
  scope: string;
}

export class SignupError extends Error {
  status: number;
  detail: string;
  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
    this.detail = detail;
  }
}

// 회원가입은 공유 request() 를 쓰지 않는다 — 401 리다이렉트/에러 본문 유실을 피하고
// 서버가 준 한국어 detail 을 필드별 메시지로 그대로 보여주기 위해.
export async function signup(payload: SignupPayload): Promise<SignupResult> {
  const response = await fetch('/api/v1/auth/signup', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    let data: { detail?: unknown } = {};
    try {
      data = await response.json();
    } catch {
      // 본문 파싱 실패는 무시하고 기본 메시지로
    }

    let message: string;
    if (typeof data.detail === 'string') {
      message = data.detail;
    } else if (Array.isArray(data.detail) && data.detail.length > 0) {
      const entry = data.detail[0] as { msg?: unknown };
      const msg = String(entry.msg ?? '').replace(/^Value error, /, '');
      message = msg || '입력한 내용을 다시 확인해 주세요';
    } else {
      message = '잠시 문제가 생겼어요. 다시 시도해 주세요';
    }

    throw new SignupError(response.status, message);
  }

  const result = (await response.json()) as SignupResult;
  setToken(result.access_token);
  return result;
}

// --- Outline (챕터 개입) APIs ---

export type { Beat, ChapterOption, OutlineChapter, OutlineResponse, Intervention, InterventionBy } from './mockOutline';

/**
 * 아웃라인 조회 (mock 폴백 포함)
 * - jobId가 없거나 'mock'이면 즉시 MOCK_OUTLINE 반환
 * - API 실패(404/501/네트워크) 또는 응답 형식 오류 시 MOCK_OUTLINE으로 폴백 — 절대 throw 안 함
 */
export async function getOutline(jobId: string): Promise<OutlineResponse> {
  // mock 모드: 네트워크 호출 없이 즉시 반환
  if (!jobId || jobId === 'mock') {
    return MOCK_OUTLINE;
  }

  try {
    const data = await request<OutlineResponse>(`/api/v1/jobs/${jobId}/outline`);

    // 형식 검증: chapters 배열이 없거나 비어있으면 mock으로 폴백
    if (!data || !Array.isArray(data.chapters) || data.chapters.length === 0) {
      return MOCK_OUTLINE;
    }

    return data;
  } catch {
    // 모든 오류(네트워크, 404, 501, 405, 500 등)는 mock으로 폴백
    return MOCK_OUTLINE;
  }
}

/**
 * 아웃라인 확정 (mock 폴백 포함)
 * - jobId가 없거나 'mock'이면 네트워크 호출 없이 성공 처리
 * - API 실패 시에도 성공으로 처리 (데모 연속성 보장) — 절대 throw 안 함
 */
export async function confirmOutline(
  jobId: string,
  interventions: Intervention[]
): Promise<{ ok: boolean; mocked: boolean }> {
  if (!jobId || jobId === 'mock') {
    return { ok: true, mocked: true };
  }

  try {
    // 백엔드는 202 + 빈 본문 가능 — request가 204/빈 본문을 이미 처리
    await request<unknown>(`/api/v1/jobs/${jobId}/outline/confirm`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ interventions }),
    });
    return { ok: true, mocked: false };
  } catch {
    // 401이면 request가 이미 /login으로 이동시킴 — 여기서는 조용히 삼킴
    return { ok: true, mocked: true };
  }
}
