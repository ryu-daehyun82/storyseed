#!/bin/bash
# 개발 환경 기동 스크립트
# 실행 권한 부여: chmod +x start.sh

# Redis/MinIO 기동
docker compose -f docker-compose.dev.yml up -d

# 백엔드 실행 (가상환경이 이미 생성되어 있다고 가정)
# 없을 경우: cd backend && python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
cd backend
source .venv/bin/activate
# 포트 8901 — frontend/vite.config.ts 의 프록시 대상과 일치해야 한다
uvicorn app.main:app --reload --port 8901
