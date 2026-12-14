# StorySeed MVP

AI를 활용해 아이디어·음성 입력에서 아동용 그림책(스토리·삽화·TTS)까지 제작하는 풀스택 웹 플랫폼입니다.
**FastAPI + SQLAlchemy + Alembic + arq + `lang-core` 백엔드**와 **React 19 + Vite 8 + TypeScript 프론트엔드**로 구성되어 있습니다.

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

## 라이선스
[MIT License](LICENSE)
