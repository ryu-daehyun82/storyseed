// safeStorage.ts
// iOS Safari 프라이빗 브라우징에서는 localStorage.setItem이 QuotaExceededError를 던져
// 로그인이 막히는 문제가 있습니다. 또한 일부 보안 모드에서는 window.localStorage 접근 자체가
// throw할 수 있습니다. 따라서 모든 접근을 try/catch로 감싸고, 실패 시 메모리 폴백으로 전환합니다.

const PROBE_KEY = '__ss_probe__';

const memoryStorage = new Map<string, string>();
let fallback = typeof window === 'undefined';
let warned = false;
let probeDone = false;
let probeResult = false;

function runProbe(): boolean {
    if (probeDone) {
        return probeResult;
    }

    probeDone = true;

    if (typeof window === 'undefined') {
        probeResult = false;
        return probeResult;
    }

    try {
        // localStorage 프로퍼티 접근 자체가 throw할 수 있으므로 try 안에서 접근
        const storage = window.localStorage;
        storage.setItem(PROBE_KEY, '1');
        storage.removeItem(PROBE_KEY);
        probeResult = true;
    } catch {
        enableFallback(undefined);
        probeResult = false;
    }

    return probeResult;
}

function enableFallback(err?: unknown): void {
    if (!fallback) {
        fallback = true;
        if (!warned) {
            warned = true;
            console.warn(
                '[safeStorage] 브라우저 저장소를 쓸 수 없어 메모리 폴백으로 전환합니다 (새로고침 시 로그인 유지 안 됨)',
                err
            );
        }
    }
}

function getStorage(): Storage | null {
    if (fallback) {
        return null;
    }

    if (!runProbe()) {
        return null;
    }

    try {
        return window.localStorage;
    } catch (err: unknown) {
        enableFallback(err);
        return null;
    }
}

export function getItem(key: string): string | null {
    const storage = getStorage();

    if (!storage) {
        return memoryStorage.get(key) ?? null;
    }

    try {
        return storage.getItem(key);
    } catch (err: unknown) {
        enableFallback(err);
        return memoryStorage.get(key) ?? null;
    }
}

export function setItem(key: string, value: string): void {
    const storage = getStorage();

    if (!storage) {
        memoryStorage.set(key, value);
        return;
    }

    try {
        storage.setItem(key, value);
        memoryStorage.set(key, value); // 메모리에도 동기화
    } catch (err: unknown) {
        enableFallback(err);
        memoryStorage.set(key, value);
    }
}

export function removeItem(key: string): void {
    const storage = getStorage();

    if (!storage) {
        memoryStorage.delete(key);
        return;
    }

    try {
        storage.removeItem(key);
        memoryStorage.delete(key);
    } catch (err: unknown) {
        enableFallback(err);
        memoryStorage.delete(key);
    }
}

export function isPersistent(): boolean {
    if (fallback) {
        return false;
    }

    if (!probeDone) {
        runProbe();
    }

    return !fallback && probeResult;
}

// 세션 스토리지용 안전한 접근 (iOS 프라이빗 모드에서 getter 자체가 throw하는 케이스 대응)
const sessionFallbackMap = new Map<string, string>();
let sessionFallbackActive = false;
let sessionWarned = false;

function warnSessionFallback(): void {
  if (!sessionWarned) {
    console.warn('[safeStorage] sessionStorage 접근 실패 — 메모리 폴백으로 전환합니다.');
    sessionWarned = true;
  }
}

export function getSessionItem(key: string): string | null {
  try {
    if (sessionFallbackActive) return sessionFallbackMap.get(key) ?? null;
    return window.sessionStorage.getItem(key);
  } catch {
    sessionFallbackActive = true;
    warnSessionFallback();
    return sessionFallbackMap.get(key) ?? null;
  }
}

export function setSessionItem(key: string, value: string): void {
  try {
    if (sessionFallbackActive) {
      sessionFallbackMap.set(key, value);
      return;
    }
    window.sessionStorage.setItem(key, value);
  } catch {
    sessionFallbackActive = true;
    warnSessionFallback();
    sessionFallbackMap.set(key, value);
  }
}

export function removeSessionItem(key: string): void {
  try {
    if (sessionFallbackActive) {
      sessionFallbackMap.delete(key);
      return;
    }
    window.sessionStorage.removeItem(key);
  } catch {
    sessionFallbackActive = true;
    warnSessionFallback();
    sessionFallbackMap.delete(key);
  }
}
