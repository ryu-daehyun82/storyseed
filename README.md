# StorySeed MVP

[![CI](https://github.com/ryu-daehyun82/storyseed/actions/workflows/ci.yml/badge.svg)](https://github.com/ryu-daehyun82/storyseed/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11+-blue.svg)
![Frontend](https://img.shields.io/badge/frontend-React%2019%20%2B%20Vite%208-61dafb.svg)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**한국어** | [English](README.en.md)

AI를 활용해 아이디어·음성 입력에서 아동용 그림책(아웃라인·스토리·삽화·TTS·PDF 내보내기)까지 제작하는 풀스택 웹 플랫폼입니다.
**FastAPI + SQLAlchemy + Alembic + arq + `lang-core` 백엔드**와 **React 19 + Vite 8 + TypeScript 프론트엔드**로 구성되어 있습니다.

## 주요 기능

- **음성/아이디어 기반 기획**: `voice_notes`, `local_stt`, `speech_understanding`, `outline` 엔진을 통한 아웃라인 생성
- **연속성/세계관 관리**: `series`, `bible`, `protagonist`, `name_guard`, `context_builder`로 시리즈·주인공 일관성 유지
- **멀티모달 페이지 생성**: `story_engine`, `illustration`, `image_understanding`, `layout`, `text_compress`, `tts`, `pdf_export`
- **비동기 작업·실시간 진행률**: `arq` 워커(`backend/app/workers/`)와 WebSocket(`api/ws.py`) 연동, 선택적 Redis / MinIO 지원

## 아키텍처

```mermaid
flowchart LR
    UI["React 19 + Vite 8 + TypeScript (:5200)"] -->|REST / WS| API["FastAPI Backend (:8901)"]
    API --> Engines["AI Engines (Outline / Story / Illustration / TTS / PDF)"]
    API --> Core["vendor/lang-core + Validator"]
    API --> DB[(SQLAlchemy + Alembic)]
    API --> Queue["arq Async Worker"]
    Queue -. optional .-> Infra[(Redis / MinIO)]
```

## 실행 방법

### 1. 사전 준비
- Python 3.11 이상 (`3.12` 권장)
- Node.js 22 이상
- Docker (선택 사항, 로컬 Redis / MinIO 사용 시)

### 2. Redis / MinIO 실행 (선택 사항)
```bash
docker compose -f docker-compose.dev.yml up -d
```

### 3. 백엔드 실행 & 테스트 (`backend/`)
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e ./vendor/lang-core
cp ../.env.example ../.env
uvicorn app.main:app --reload --port 8901
```
백엔드 단위 테스트 실행:
```bash
cd backend
pytest -q
```

> 포트 `8901`은 `frontend/vite.config.ts`의 프록시 대상과 일치해야 합니다.

### 4. 프론트엔드 실행 & 검증 (`frontend/`)
```bash
cd frontend
npm install
npm run dev      # 개발 서버 (포트 5200)
npm run lint     # oxlint
npm run build    # tsc -b && vite build
```

### 검증 현황
- 백엔드: `pytest -q` **778 passed** (`backend/`, GitHub Actions CI Python 3.11/3.12 통과)
- 프론트엔드: `oxlint` **0 errors**, `tsc -b && vite build` 통과 (Node 22 CI)

## 디렉터리 구조
```text
.
├── backend/
│   ├── app/
│   │   ├── api/          # REST / WebSocket API 라우터
│   │   ├── core/         # 설정 및 공통 유틸
│   │   ├── engines/      # 스토리/삽화/컨텍스트 AI 엔진 계층
│   │   ├── models/       # SQLAlchemy 모델
│   │   ├── services/     # 도메인 서비스
│   │   └── workers/      # arq 비동기 워커
│   ├── alembic/          # DB 마이그레이션
│   ├── tests/            # 백엔드 테스트 스위트
│   ├── vendor/lang-core/ # 로컬 번들 언어 분석 코어 패키지
│   └── requirements.txt
├── frontend/             # React 19 + Vite 8 + TypeScript 클라이언트
├── docker-compose.dev.yml
├── .env.example
└── start.sh
```

## 관련 프로젝트

| 저장소 | 설명 |
|---|---|
| [`slidegraph-plugin`](https://github.com/ryu-daehyun82/slidegraph-plugin) | 편집 가능한 객체 기반 슬라이드·문서 IR(PPTX/PDF/HTML/SVG) 플러그인 |
| [`hallucination-cure`](https://github.com/ryu-daehyun82/hallucination-cure) | 근거 기반 3치(`TRUE` / `FALSE` / `UNKNOWN`) 환각 검증 게이트 |
| [`aica-orchestrator`](https://github.com/ryu-daehyun82/aica-orchestrator) | 서명 허가·예산 예약·멱등 추론 기반 AI 실행 통제 및 하이브리드 라우팅 커널 |

## 라이선스
[MIT License](LICENSE)
