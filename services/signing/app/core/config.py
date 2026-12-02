from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "invoice-signing-service"
    app_env: str = "local"
    log_level: str = "INFO"

    db_host: str = "mysql"
    db_port: int = 3306
    db_user: str = "invoice_user"
    db_password: str = ""
    db_name: str = "invoice_processing"
    db_echo: bool = False

    redis_host: str = "redis"
    redis_port: int = 6379
    redis_db: int = 0
    redis_password: str | None = None

    provider_min_latency_ms: int = 300
    provider_max_latency_ms: int = 800
    provider_503_rate: float = 0.25
    provider_corrupt_rate: float = 0.05
    provider_max_concurrent_per_second: int = 20

    signing_global_concurrency: int = 20
    signing_max_attempts: int = 5
    signing_lease_ttl_seconds: int = 30
    signing_lease_renew_seconds: int = 10
    signing_processing_wait_seconds: float = 6.0
    signing_processing_poll_ms: int = 100
    signing_backoff_base_ms: int = 100
    signing_backoff_max_ms: int = 2000
    signing_backoff_jitter_ratio: float = 0.25

    @property
    def database_url(self) -> str:
        return (
            f"mysql+asyncmy://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @property
    def redis_url(self) -> str:
        auth = f":{self.redis_password}@" if self.redis_password else ""
        return f"redis://{auth}{self.redis_host}:{self.redis_port}/{self.redis_db}"


settings = Settings()
