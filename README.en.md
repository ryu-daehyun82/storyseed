# StorySeed MVP

[![CI](https://github.com/ryu-daehyun82/storyseed/actions/workflows/ci.yml/badge.svg)](https://github.com/ryu-daehyun82/storyseed/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11+-blue.svg)
![Frontend](https://img.shields.io/badge/frontend-React%2019%20%2B%20Vite%208-61dafb.svg)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

[한국어](README.md) | **English**

A full-stack web platform for creating children's illustrated storybooks—from voice or text ideas to outlines, stories, illustrations, TTS narration, and PDF export.
Built with a **FastAPI + SQLAlchemy + Alembic + arq + `lang-core` backend** and a **React 19 + Vite 8 + TypeScript frontend**.

## Key Features

- **Voice & Idea Intake**: outline generation backed by `voice_notes`, `local_stt`, `speech_understanding`, and `outline` engines
- **Series & Continuity Management**: `series`, `bible`, `protagonist`, `name_guard`, and `context_builder`
- **Multimodal Page Pipeline**: `story_engine`, `illustration`, `image_understanding`, `layout`, `text_compress`, `tts`, and `pdf_export`
- **Async Jobs & Live Updates**: `arq` workers (`backend/app/workers/`) and WebSocket updates (`api/ws.py`), with optional Redis / MinIO

## Architecture

```mermaid
flowchart LR
    UI["React 19 + Vite 8 + TypeScript (:5200)"] -->|REST / WS| API["FastAPI Backend (:8901)"]
    API --> Engines["AI Engines (Outline / Story / Illustration / TTS / PDF)"]
    API --> Core["vendor/lang-core + Validator"]
    API --> DB[(SQLAlchemy + Alembic)]
    API --> Queue["arq Async Worker"]
    Queue -. optional .-> Infra[(Redis / MinIO)]
```

## Quick Start

### 1. Prerequisites
- Python 3.11+ (`3.12` recommended)
- Node.js 22+
- Docker (optional, for local Redis / MinIO)

### 2. Start Redis / MinIO (Optional)
```bash
docker compose -f docker-compose.dev.yml up -d
```

### 3. Run & Test Backend (`backend/`)
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e ./vendor/lang-core
cp ../.env.example ../.env
uvicorn app.main:app --reload --port 8901
```
Run backend tests:
```bash
cd backend
pytest -q
```

> Port `8901` must match the proxy target configured in `frontend/vite.config.ts`.

### 4. Run & Verify Frontend (`frontend/`)
```bash
cd frontend
npm install
npm run dev      # dev server on port 5200
npm run lint     # oxlint
npm run build    # tsc -b && vite build
```

### Verification Status
- Backend: `pytest -q` **778 passed** (`backend/`, passing in GitHub Actions CI for Python 3.11 / 3.12)
- Frontend: `oxlint` **0 errors**, `tsc -b && vite build` passing (Node 22 CI)

## Directory Structure
```text
.
├── backend/
│   ├── app/
│   │   ├── api/          # REST / WebSocket API routers
│   │   ├── core/         # configuration and shared utilities
│   │   ├── engines/      # story / illustration / context AI engines
│   │   ├── models/       # SQLAlchemy models
│   │   ├── services/     # domain services
│   │   └── workers/      # arq async workers
│   ├── alembic/          # DB migrations
│   ├── tests/            # backend test suite
│   ├── vendor/lang-core/ # bundled language analysis core package
│   └── requirements.txt
├── frontend/             # React 19 + Vite 8 + TypeScript client
├── docker-compose.dev.yml
├── .env.example
└── start.sh
```

## Related Projects

| Repository | Role |
|---|---|
| [`slidegraph-plugin`](https://github.com/ryu-daehyun82/slidegraph-plugin) | Editable object-based slide IR (`PPTX`/`PDF`/`HTML`/`SVG`) library and MCP/Actions plugin |
| [`hallucination-cure`](https://github.com/ryu-daehyun82/hallucination-cure) | Evidence-bound three-valued (`TRUE` / `FALSE` / `UNKNOWN`) claim verification gate |
| [`aica-orchestrator`](https://github.com/ryu-daehyun82/aica-orchestrator) | AI execution governance kernel with signed permits, bounded budgets and guarded runners |

## License
[MIT License](LICENSE)
