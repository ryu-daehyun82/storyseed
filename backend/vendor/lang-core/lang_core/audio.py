"""WAV 포락선 — stdlib 만. 16-bit/8-bit/32-bit PCM, 다채널은 평균으로 모노화."""
from __future__ import annotations

import array
import math
import wave
from dataclasses import dataclass
from typing import List, Tuple


@dataclass
class Envelope:
    rms: List[float]        # 프레임별 RMS
    frame_sec: float        # 프레임 길이(초)
    max_amp: float          # 샘플 최대 절대값(비트폭 기준)
    sr: int
    duration_sec: float


def read_mono(path: str) -> Tuple[List[int], int, float]:
    """wave 로 읽어 (모노 정수 샘플, framerate, max_amp).

    sampwidth 1 → 'b' (WAV 8bit 는 unsigned 이므로 128 빼기), 2 → 'h', 4 → 'i'.
    다채널은 채널 평균. array 모듈 사용.
    """
    with wave.open(path, "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

    if sampwidth == 1:
        typecode = "B"
        bias = 128
        max_amp = 128.0
    elif sampwidth == 2:
        typecode = "h"
        bias = 0
        max_amp = 32768.0
    elif sampwidth == 4:
        typecode = "i"
        bias = 0
        max_amp = 2147483648.0
    else:
        raise ValueError(f"unsupported sampwidth: {sampwidth}")

    arr = array.array(typecode)
    arr.frombytes(raw)

    if n_channels <= 1:
        samples = [int(v) - bias for v in arr]
        return samples, framerate, max_amp

    # 다채널 → 채널 평균으로 모노화
    total = len(arr) // n_channels
    samples: List[int] = []
    for i in range(total):
        base = i * n_channels
        acc = 0
        for c in range(n_channels):
            acc += int(arr[base + c]) - bias
        samples.append(int(round(acc / n_channels)))
    return samples, framerate, max_amp


def envelope(samples: List[int], sr: int, max_amp: float, frame_ms: int = 10) -> Envelope:
    """프레임별 RMS 를 계산한다. 마지막 짧은 프레임도 포함."""
    flen = max(1, sr * frame_ms // 1000)
    rms: List[float] = []
    n = len(samples)
    i = 0
    while i < n:
        end = min(i + flen, n)
        acc = 0.0
        for j in range(i, end):
            v = samples[j]
            acc += float(v) * float(v)
        cnt = end - i
        rms.append(math.sqrt(acc / cnt) if cnt > 0 else 0.0)
        i = end

    duration_sec = (n / sr) if sr > 0 else 0.0
    frame_sec = flen / sr if sr > 0 else 0.0
    return Envelope(rms=rms, frame_sec=frame_sec, max_amp=max_amp,
                    sr=sr, duration_sec=duration_sec)


def load_envelope(path: str, frame_ms: int = 10) -> Envelope:
    samples, sr, max_amp = read_mono(path)
    return envelope(samples, sr, max_amp, frame_ms=frame_ms)
