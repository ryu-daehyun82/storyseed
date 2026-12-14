from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "dev"
    database_url: str = "sqlite:///./storyseed_dev.db"
    redis_url: str = "redis://localhost:6379/0"
    s3_endpoint: str = "http://localhost:9000"
    s3_access_key: str = "storyseed"
    s3_secret_key: str = "storyseed-dev-secret"
    s3_bucket: str = "storyseed-dev"
    openai_api_key: str = ""
    illust_backend: str = "openai"                   # openai | gpu | gpu2 — 삽화 생성 백엔드
    # gpu2 = 2단 구성. 1단 Qwen-Image-Edit 이 장면·구도를, 2단 FLUX klein 이 원화 화풍을 맡는다.
    # klein 단독은 참조를 구도 템플릿으로 복제해 12쪽 중 8쪽이 배경 없는 시트로 나왔다(실측).
    # 1단 확산 스텝. 시간은 스텝에 완전히 선형이다(스텝당 7.0초 실측).
    # 28·20·14 의 결과가 구분되지 않았고 8 에서 무너진다(달이 흐려지고 캐릭터 색이 뭉갠다).
    # 14 로 12쪽 책 실측: 45.8분 → 28.1분, 잔재 0쪽·캐릭터 일관성 유지.
    # 2단(illust_gpu_steps)은 28 그대로 둔다 — 원화 화풍을 입히는 단계이고 쪽당 57초라 비중이 작다.
    illust_gpu_stage1_steps: int = 14
    illust_gpu_stage1_cfg: float = 4.0               # 1단 true CFG. klein 과 달리 Qwen 은 CFG 가 동작한다
    illust_gpu_url: str = "http://127.0.0.1:8189"    # GPU 삽화 API (SSH 터널 경유)
    illust_gpu_steps: int = 28                       # 확산 스텝. 줄이면 캐릭터 일관성이 깨진다(실측 확인)
    illust_max_refs: int = 3                         # 참조 시트 장수. 많을수록 일관성↑ 구도 다양성↓(실측)
    illust_gpu_ref_blur: float = 4.0                 # GPU 참조 블러 반경. 0=끔. 크면 구도는 풀리나 캐릭터가 흐려진다(실측)
    # STT_PROVIDER 환경변수로 전환 가능하며 로컬 실패 시 OpenAI로 자동 폴백한다
    stt_provider: str = "local"          # local | openai — 로컬 실패 시 자동으로 openai 폴백
    stt_local_model: str = "mlx-community/whisper-large-v3-turbo"
    stt_warmup: bool = True              # 워커 기동 시 모델 예열 여부
    jwt_secret: str = "change-me"
    # 부모 PIN 게이트. 테스터 데모는 부모 전용 전제라 기본 꺼짐(로그인 사용자를 부모로 간주).
    parent_gate_enabled: bool = False
    # 언어 샘플 스냅샷(lang_core). 음성 메모 전사 뒤 아동 발화를 분석해 child_language_snapshots 에 남긴다.
    # 보호자에게 노출하지 않는다. 끄면 분석·저장을 모두 건너뛴다(기존 흐름 무변경).
    lang_snapshot_enabled: bool = True
    cors_origins_str: str = Field(default="http://localhost:5200", validation_alias="CORS_ORIGINS")

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins_str.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
