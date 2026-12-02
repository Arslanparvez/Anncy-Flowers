"""Environment-backed configuration; secrets are never committed to source."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)


def _csv(name: str, default: str) -> tuple[str, ...]:
    return tuple(value.strip() for value in os.getenv(name, default).split(",") if value.strip())


@dataclass(frozen=True)
class Settings:
    firebase_credentials: str | None
    firebase_project_id: str | None
    cors_origins: tuple[str, ...]
    r2_endpoint: str | None
    r2_access_key_id: str | None
    r2_secret_access_key: str | None
    r2_bucket: str
    r2_presign_ttl_seconds: int
    max_upload_bytes: int
    firebase_service_account_json: str | None = field(default=None, repr=False)
    translation_models_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parents[1] / ".translation-models")

    @classmethod
    def from_env(cls) -> "Settings":
        credentials_path = os.getenv("FIREBASE_CRED") or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
        ttl = int(os.getenv("R2_PRESIGN_TTL_SECONDS", "300"))
        max_upload = int(os.getenv("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))
        if not 30 <= ttl <= 3600:
            raise ValueError("R2_PRESIGN_TTL_SECONDS must be between 30 and 3600")
        if not 1 <= max_upload <= 100 * 1024 * 1024:
            raise ValueError("MAX_UPLOAD_BYTES must be between 1 and 104857600")
        return cls(
            firebase_credentials=credentials_path,
            firebase_project_id=os.getenv("FIREBASE_PROJECT_ID"),
            cors_origins=_csv("CORS_ORIGINS", "http://localhost:4200"),
            r2_endpoint=os.getenv("R2_ENDPOINT"),
            r2_access_key_id=os.getenv("R2_KEY"),
            r2_secret_access_key=os.getenv("R2_SECRET"),
            r2_bucket=os.getenv("R2_BUCKET", "anncy-private-files"),
            r2_presign_ttl_seconds=ttl,
            max_upload_bytes=max_upload,
            firebase_service_account_json=os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON"),
            translation_models_dir=Path(os.getenv("TRANSLATION_MODELS_DIR", str(Path(__file__).resolve().parents[1] / ".translation-models"))),
        )


settings = Settings.from_env()
