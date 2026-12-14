"""유창성 후보 추출 — 오디오 포락선 기반. 모든 임계값은 잠정값."""
from __future__ import annotations

import math
from typing import List, Optional, Tuple

from ..contracts import FeatureEvent
from ..audio import Envelope

EXTRACTOR = "rule:fluency/0.1"

# --- 임계값(잠정) ---
VOICED_PEAK_RATIO = 0.15      # 프레임 RMS 최대값 대비 유성 판정 비율(잠정)
VOICED_AMP_RATIO = 0.005      # 비트폭 최대 진폭 대비 유성 판정 비율(잠정)

MIN_VOICED_SEC = 0.05         # 유성 구간 최소 길이 초(잠정)
MIN_PAUSE_SEC = 0.20          # 휴지 최소 길이 초(잠정)
LONG_PAUSE_SEC = 1.0          # 긴 휴지 기준 초(잠정)

SYLLABLE_PROMINENCE = 0.30    # 구간 최대값 대비 음절 피크 최소 비율(잠정)
SYLLABLE_MIN_GAP_SEC = 0.08   # 음절 피크 간 최소 간격 초(잠정)

REP_MAX_GAP_SEC = 0.6         # 반복 후보 인접 구간 간격 상한 초(잠정)
REP_DUR_TOL = 0.25            # 반복 후보 길이 상대 차 허용(잠정)
REP_MAX_SEG_SEC = 1.0         # 반복 후보 구간 길이 상한 초(잠정)
REP_MIN_CORR = 0.85           # 반복 후보 파형 상관 하한(잠정)

PROLONG_MIN_SEC = 1.2         # 연장 후보 최소 길이 초(잠정)
PROLONG_MAX_CV = 0.25         # 연장 후보 RMS 변동계수 상한(잠정)

BLOCK_MIN_PAUSE_SEC = 0.8     # 막힘 후보 최소 휴지 초(잠정)
BLOCK_ONSET_RATIO = 0.6       # 다음 구간 첫 프레임 평균 대비 비율(잠정)
BLOCK_WORD_GAP_SEC = 1.0      # 단어 간 간격 기준 초(잠정)


def voiced_segments(env: Envelope) -> List[Tuple[int, int]]:
    """rms >= thr 인 프레임 런 중 MIN_VOICED_SEC 이상인 것만 (start, end_exclusive)."""
    if not env.rms:
        return []
    peak = max(env.rms)
    thr = max(peak * VOICED_PEAK_RATIO, env.max_amp * VOICED_AMP_RATIO)

    segs: List[Tuple[int, int]] = []
    n = len(env.rms)
    i = 0
    while i < n:
        if env.rms[i] >= thr:
            start = i
            while i < n and env.rms[i] >= thr:
                i += 1
            end = i
            if (end - start) * env.frame_sec >= MIN_VOICED_SEC:
                segs.append((start, end))
        else:
            i += 1
    return segs


def _resample(vals: List[float], n: int = 20) -> List[float]:
    """선형 보간으로 n 점 리샘플. len(vals)==1 이면 그 값을 n 번."""
    if not vals:
        return [0.0] * n
    if len(vals) == 1:
        return [vals[0]] * n
    if n <= 1:
        return [vals[0]]
    out: List[float] = []
    m = len(vals) - 1
    for k in range(n):
        pos = (m) * k / (n - 1)
        lo = int(math.floor(pos))
        hi = min(lo + 1, m)
        frac = pos - lo
        out.append(vals[lo] * (1.0 - frac) + vals[hi] * frac)
    return out


def _pearson(a: List[float], b: List[float]) -> float:
    """피어슨 상관. 분산 0 이면 0.0."""
    n = min(len(a), len(b))
    if n == 0:
        return 0.0
    ma = sum(a[:n]) / n
    mb = sum(b[:n]) / n
    va = 0.0
    vb = 0.0
    cov = 0.0
    for i in range(n):
        da = a[i] - ma
        db = b[i] - mb
        cov += da * db
        va += da * da
        vb += db * db
    if va <= 0.0 or vb <= 0.0:
        return 0.0
    return cov / math.sqrt(va * vb)


def _syllable_peaks(seg_rms: List[float], frame_sec: float) -> int:
    """3프레임 이동평균 후 국소최대이면서 충분히 도드라진 피크 수."""
    n = len(seg_rms)
    if n == 0:
        return 0
    if n <= 2:
        return 1

    # 3프레임 이동평균(가장자리는 가능한 범위 평균)
    sm: List[float] = []
    for i in range(n):
        lo = max(0, i - 1)
        hi = min(n, i + 2)
        sm.append(sum(seg_rms[lo:hi]) / (hi - lo))

    seg_max = max(seg_rms)
    floor = seg_max * SYLLABLE_PROMINENCE

    last_adopted = None
    count = 0
    for i in range(n):
        v = sm[i]
        left = sm[i - 1] if i > 0 else None
        right = sm[i + 1] if i + 1 < n else None

        # 국소최대: 이웃보다 크거나 같고, 한쪽은 엄격히 큼
        ge_left = (left is None) or (v >= left)
        ge_right = (right is None) or (v >= right)
        strict_left = (left is None) or (v > left)
        strict_right = (right is None) or (v > right)
        is_peak = ge_left and ge_right and (strict_left or strict_right)
        if not is_peak:
            continue
        if seg_rms[i] < floor:
            continue
        if last_adopted is not None and (i - last_adopted) * frame_sec < SYLLABLE_MIN_GAP_SEC:
            continue
        last_adopted = i
        count += 1
    return count


def _evidence(sample, word_timestamps: Optional[List[dict]],
              t0: float, t1: float) -> Tuple[str, int, int]:
    """(evidence_text, pos_start, pos_end) 계산."""
    if word_timestamps:
        hits = [w for w in word_timestamps
                if isinstance(w, dict)
                and float(w.get("e", 0.0)) >= t0 and float(w.get("s", 0.0)) <= t1]
        if hits:
            text = " ".join(str(w.get("w", "")) for w in hits)
            if text:
                sample_text = getattr(sample, "text", "") or ""
                pos = sample_text.find(text)
                if pos >= 0:
                    return text, pos, pos + len(text)
                return text, 0, 0
    return f"[audio {t0:.2f}-{t1:.2f}s]", 0, 0


def extract(sample, env: Optional[Envelope],
            word_timestamps: Optional[List[dict]] = None,
            audio_quality_ok: bool = True) -> Tuple[dict, List[FeatureEvent]]:
    """유창성 metrics/events 계산. env 가 None 이면 audio_present=False."""
    if env is None:
        return {"audio_present": False}, []

    frame_sec = env.frame_sec
    duration = env.duration_sec
    segs = voiced_segments(env)

    speech_sec = sum((e - s) for s, e in segs) * frame_sec
    pause_sec_total = duration - speech_sec
    pause_ratio = (pause_sec_total / duration) if duration > 0 else 0.0

    # 유성 구간 사이의 비유성 런만 휴지로 계산(앞뒤 무음 제외)
    n_pauses = 0
    long_pause_count = 0
    pauses: List[Tuple[int, int]] = []   # (start_frame, end_frame_exclusive)
    for k in range(len(segs) - 1):
        gap_start = segs[k][1]
        gap_end = segs[k + 1][0]
        gap_len_sec = (gap_end - gap_start) * frame_sec
        if gap_len_sec >= MIN_PAUSE_SEC:
            n_pauses += 1
            pauses.append((gap_start, gap_end))
            if gap_len_sec >= LONG_PAUSE_SEC:
                long_pause_count += 1

    # 음절 추정
    syllables_est = 0
    for s, e in segs:
        syllables_est += _syllable_peaks(env.rms[s:e], frame_sec)

    articulation_rate = (syllables_est / speech_sec) if speech_sec > 0 else 0.0

    events: List[FeatureEvent] = []

    # --- 반복 후보 ---
    similar: List[bool] = []
    for i in range(len(segs) - 1):
        s1, e1 = segs[i]
        s2, e2 = segs[i + 1]
        gap = (s2 - e1) * frame_sec
        d1 = (e1 - s1) * frame_sec
        d2 = (e2 - s2) * frame_sec
        ok = (gap < REP_MAX_GAP_SEC
              and d1 <= REP_MAX_SEG_SEC and d2 <= REP_MAX_SEG_SEC)
        if ok:
            denom = max(d1, d2)
            if denom > 0 and abs(d1 - d2) / denom <= REP_DUR_TOL:
                r = _pearson(_resample(env.rms[s1:e1]), _resample(env.rms[s2:e2]))
                ok = r >= REP_MIN_CORR
            else:
                ok = False
        similar.append(ok)

    i = 0
    while i < len(similar):
        if similar[i]:
            j = i
            while j < len(similar) and similar[j]:
                j += 1
            run_len = j - i + 1  # 구간 수
            if run_len >= 2:
                first_seg = segs[i]
                last_seg = segs[j]
                t0 = first_seg[0] * frame_sec
                t1 = last_seg[1] * frame_sec
                text, ps, pe = _evidence(sample, word_timestamps, t0, t1)
                events.append(FeatureEvent(
                    type="REPETITION_CANDIDATE", gate="REVIEW", confidence=0.6,
                    extractor=EXTRACTOR, t_start=round(t0, 3), t_end=round(t1, 3),
                    value=run_len, count=run_len,
                    severity=round(min(1.0, (run_len - 1) / 4.0), 3),
                    evidence_text=text, pos_start=ps, pos_end=pe,
                ))
            i = j
        else:
            i += 1

    # --- 연장 후보 ---
    for s, e in segs:
        dur = (e - s) * frame_sec
        if dur < PROLONG_MIN_SEC:
            continue
        seg_rms = env.rms[s:e]
        if not seg_rms:
            continue
        mean = sum(seg_rms) / len(seg_rms)
        if mean <= 0:
            continue
        var = sum((v - mean) ** 2 for v in seg_rms) / len(seg_rms)
        cv = math.sqrt(var) / mean
        if cv <= PROLONG_MAX_CV:
            t0 = s * frame_sec
            t1 = e * frame_sec
            text, ps, pe = _evidence(sample, word_timestamps, t0, t1)
            events.append(FeatureEvent(
                type="PROLONGATION_CANDIDATE", gate="REVIEW", confidence=0.6,
                extractor=EXTRACTOR, t_start=round(t0, 3), t_end=round(t1, 3),
                value=round(dur, 3), count=1,
                severity=round(min(1.0, dur / 3.0), 3),
                evidence_text=text, pos_start=ps, pos_end=pe,
            ))

    # --- 막힘 후보(오디오 기반) ---
    audio_block_ranges: List[Tuple[float, float]] = []
    for k in range(len(segs) - 1):
        gap_start = segs[k][1]
        gap_end = segs[k + 1][0]
        gap_sec = (gap_end - gap_start) * frame_sec
        if gap_sec < BLOCK_MIN_PAUSE_SEC:
            continue
        nxt_s, nxt_e = segs[k + 1]
        onset_end = min(nxt_s + 3, nxt_e)
        onset = env.rms[nxt_s:onset_end]
        if not onset:
            continue
        onset_mean = sum(onset) / len(onset)
        seg_max = max(env.rms[nxt_s:nxt_e]) if nxt_e > nxt_s else 0.0
        if onset_mean < seg_max * BLOCK_ONSET_RATIO:
            continue
        t0 = gap_start * frame_sec
        t1 = nxt_s * frame_sec
        audio_block_ranges.append((t0, t1))
        text, ps, pe = _evidence(sample, word_timestamps, t0, t1)
        events.append(FeatureEvent(
            type="BLOCK_CANDIDATE", gate="REVIEW", confidence=0.6,
            extractor=EXTRACTOR, t_start=round(t0, 3), t_end=round(t1, 3),
            value=round(gap_sec, 3), count=1,
            severity=round(min(1.0, gap_sec / 2.0), 3),
            evidence_text=text, pos_start=ps, pos_end=pe,
        ))

    # --- 막힘 후보(단어 시각 기반) ---
    if word_timestamps:
        wl = sorted(
            [w for w in word_timestamps if isinstance(w, dict)],
            key=lambda w: float(w.get("s", 0.0)),
        )
        for k in range(len(wl) - 1):
            a = wl[k]
            b = wl[k + 1]
            a_e = float(a.get("e", 0.0))
            b_s = float(b.get("s", 0.0))
            if b_s - a_e < BLOCK_WORD_GAP_SEC:
                continue
            overlap = False
            for r0, r1 in audio_block_ranges:
                if a_e < r1 and b_s > r0:
                    overlap = True
                    break
            if overlap:
                continue
            text = f"{a.get('w', '')} … {b.get('w', '')}"
            sample_text = getattr(sample, "text", "") or ""
            pos = sample_text.find(text)
            if pos >= 0:
                ps, pe = pos, pos + len(text)
            else:
                ps, pe = 0, 0
            events.append(FeatureEvent(
                type="BLOCK_CANDIDATE", gate="REVIEW", confidence=0.6,
                extractor=EXTRACTOR, t_start=round(a_e, 3), t_end=round(b_s, 3),
                value=round(b_s - a_e, 3), count=1,
                severity=round(min(1.0, (b_s - a_e) / 2.0), 3),
                evidence_text=text, pos_start=ps, pos_end=pe,
            ))

    rep_count = sum(1 for ev in events if ev.type == "REPETITION_CANDIDATE")
    pro_count = sum(1 for ev in events if ev.type == "PROLONGATION_CANDIDATE")
    blk_count = sum(1 for ev in events if ev.type == "BLOCK_CANDIDATE")

    metrics = {
        "audio_present": True,
        "audio_duration_sec": round(duration, 3),
        "speech_sec": round(speech_sec, 3),
        "pause_ratio": round(pause_ratio, 3),
        "n_voiced_segments": len(segs),
        "n_pauses": n_pauses,
        "long_pause_count": long_pause_count,
        "syllables_est": syllables_est,
        "articulation_rate": round(articulation_rate, 3),
        "repetition_candidates": rep_count,
        "prolongation_candidates": pro_count,
        "block_candidates": blk_count,
        "audio_quality_ok": bool(audio_quality_ok),
    }
    return metrics, events
