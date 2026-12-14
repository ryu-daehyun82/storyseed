# StorySeed 변경 기록

## 2026-08-06 — 최초 커밋 + 삽화 생성 병렬화

> **커밋 기록 주의**: 이 작업은 커밋 `20f0208f9` 에 들어가 있으나, 해당 커밋의 메시지는
> `docs(as): v16 로드맵 완료 표시 — ZZ·AB·AC 세 트랙 완주, 이월분 여덟 사이클째 유지` 이다.
> 두 세션이 같은 브랜치(`feat/storyseed-illustration-parallel`)에서 동시에 작업하던 중
> 다른 세션의 `git add -A` 계열 커밋이 이쪽에서 스테이징해 둔 StorySeed 271개 파일을
> 함께 삼켰다. 코드는 온전하나 메시지가 내용과 맞지 않으므로 여기에 실제 내용을 남긴다.
> 히스토리 재작성(`git reset`)은 다른 세션의 진행 중 작업을 깨뜨리므로 하지 않았다.

`20f0208f9` 는 271 files / +44,742 로, agent-studio 로드맵 문서 6줄 수정과
**StorySeed 프로젝트 전체(최초 등록) + 아래 변경**이 한 덩어리로 묶여 있다.

### 삽화 생성 병렬화

페이지 삽화를 한 장씩 직렬로 만들던 루프를 동시 실행으로 바꿨다.

- `generate_page_illustration` 을 둘로 분리
  - `render_page_illustration` — async, DB 미접근. 참조 이미지 로드 → 이미지 API 호출 →
    WebP 인코딩 → 썸네일 생성까지. 여러 페이지를 `asyncio.gather` 로 동시에 돌릴 수 있다.
  - `persist_page_illustration` — 동기. 버전 계산 · `is_current` 갱신 · 스토리지 업로드 · INSERT.
  - 기존 이름은 둘을 순차 호출하는 호환 래퍼로 유지.
  - 분리 이유: 동기 SQLAlchemy Session 은 태스크 간 공유가 불가능하고 SQLite writer 는
    하나뿐이다. 새 세션을 만드는 대신 네트워크 대기만 떼어내면 세션 공유 · 버전 경쟁 ·
    writer 경합이 원천적으로 발생하지 않는다.
- `illustration_handler` — 전 페이지 동시 렌더(`return_exceptions=True`) 후 페이지 순서대로 저장.
  한 페이지 실패가 나머지를 죽이지 않고 로그만 남기고 건너뛴다.
- `generate_character_sheet` — 3종 뷰(front/side/expressions)도 `gather` 로 동시 생성.
  키 순서는 보존한다(front 가 참조 이미지 1순위).
- `IMAGE_CONCURRENCY` 2 → 4. 세마포어는 이미 있었으나 직렬 루프 탓에 항상 1개만 쓰였다.
- 페이지 단위 진행률 이벤트 추가(`0.45 + 0.30 × n/N`). 단계 통짜 진행률로는 수 분간
  막대가 멈춘 것처럼 보였다.

### 이미지 예산을 페이지 수 연동으로 전환

- 고정 상수 15로는 페이지 옵션 12/16/20 을 덮지 못했다. 20페이지 책은 필요 이미지가
  20 + 시트 3 = 23 이라 **반드시 실패**했다(뒷 페이지 삽화 누락 → 조판에서
  `RuntimeError: 페이지 N의 삽화가 없습니다`).
- `image_budget_for(page_count) = max(page_count + SHEET_ALLOWANCE, MAX_IMAGES_PER_BOOK)`.
  `SHEET_ALLOWANCE = 4`(텍스트 기반 시트 3장 + 여유 1), 하한 18.
- 캐릭터는 현재 배선상 책당 1명만 등록된다. `bible_service.register_new_characters()` 는
  구현돼 있으나 호출처가 없다(미배선). 따라서 시트는 최대 3장이다.

### 미디어 오류 구분 (404 vs 503)

- `api/media.py` 가 모든 예외를 404 로 뭉개, MinIO 다운을 "이미지 없음"으로 오진했다.
  실제로 이 때문에 전 페이지 엑박의 원인 추적이 어려웠다.
- `ClientError` 의 코드가 `NoSuchKey`/`NoSuchBucket`(또는 HTTP 404)일 때만 404,
  그 밖의 S3 오류 · 연결 실패 · 기타 예외는 **503 + 에러 로깅**.
- 테스트 `FakeStorage` 도 실제 boto3 처럼 `ClientError` 를 던지도록 현실화.

### 뷰어 프리페치

- `C05_BookViewer` 가 현재 페이지 이미지만 받아 페이지를 넘길 때마다 비어 보였다.
  앞뒤 1장을 `new Image()` 로 미리 받아 immutable 캐시에 태운다.

### 실측

`JobStep.latency_ms` 기준. 직렬 baseline 은 2026-08-05 실행 12건의 중앙값.

| 조건 | 페이지 | 시트 | ILLUSTRATION | 전체 |
|---|---:|---:|---:|---:|
| 직렬 baseline (n=12) | 12 | 0 | 250.2s | 456.0s |
| 페이지 병렬 | 12 | 0 | **51.1s** | 175.5s |
| + 신규 캐릭터(시트 직렬) | 12 | 3 | 101.5s | 219.9s |
| + 시트 병렬 | 12 | 3 | **81.6s** | 183.2s |
| 20페이지(예산 연동) | 20 | 3 | 117.3s | 249.5s |

- 시트 없는 12페이지 책: **4.9배** 단축.
- 20페이지 책: 이전에는 생성 자체가 불가능했고, 예산 연동 후 성공(예산 24 / 실사용 23 / 삽화 20-20).
- 비용은 변하지 않는다. 호출 수는 그대로이고 동시에 보낼 뿐이다(12페이지 $0.165, 20페이지 $0.253).
- 동시성 4의 이론 상한(4배)을 넘는 이유: 직렬에서는 이미지마다 WebP 인코딩 · 업로드 ·
  커밋이 API 대기 뒤에 붙었는데, 이제 그 오버헤드가 다른 페이지의 API 대기와 겹친다.

### 검증

백엔드 622 passed, 프런트 `tsc --noEmit` 통과, 실제 책 5권 생성.

### 알려진 남은 것

- `arq` 워커는 `--reload` 대상이 아니다. 엔진/핸들러 수정 후에는
  `launchctl kickstart -k gui/501/com.storyseed.worker` 로 재기동해야 반영된다.
- ~~`README.md` 와 `start.sh` 의 포트 8900 은 낡았다~~ → 2026-08-13 수정. 실제 운영 포트는
  **8901** (`frontend/vite.config.ts` 프록시 대상)이며 문서·기동 스크립트 모두 일치시켰다.
