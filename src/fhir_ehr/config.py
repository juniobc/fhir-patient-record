"""Runtime configuration, read from ``EHR_*`` environment variables."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EHR_", env_file=".env", extra="ignore")

    database_url: str = "sqlite+pysqlite:///./ehr.db"
    base_url: str = "http://localhost:8000"
    #: Create tables on start-up (dev/tests). Production uses ``alembic upgrade head``.
    auto_create_schema: bool = False

    # --- FHIR behaviour -------------------------------------------------
    default_page_size: int = 20
    max_page_size: int = 100
    max_bundle_entries: int = 100
    enforce_referential_integrity: bool = True
    require_if_match: bool = False
    allow_update_as_create: bool = True

    # --- security ---------------------------------------------------------
    auth_mode: Literal["builtin", "oidc", "disabled"] = "builtin"
    jwt_secret: SecretStr = SecretStr("dev-only-secret-change-me-dev-only-secret")
    jwt_issuer: str = "http://localhost:8000"
    jwt_audience: str = "fhir-patient-record"
    token_ttl_seconds: int = 3600
    oidc_jwks_url: str | None = None
    oidc_issuer: str | None = None
    #: The built-in authorization server only exists to make the demo usable offline.
    enable_demo_auth: bool = True
    demo_password: SecretStr = SecretStr("demo-password")
    consent_policy: Literal["opt-out", "opt-in"] = "opt-out"
    #: Key for pseudonymisation (HMAC). Must be set explicitly outside development.
    pseudonym_key: SecretStr = SecretStr("dev-only-pseudonym-key")

    # --- document ingestion -------------------------------------------------
    ingest_max_bytes: int = 10_000_000
    #: Free-text/PDF extraction sends the *identifiable* document to the model. Hosted models are
    #: refused unless the operator opts in (local models such as Ollama are always allowed).
    ingest_allow_remote_llm: bool = False

    #: The assistant may send the user's *sentence* (not patient data) to a hosted model to
    #: classify phrasings its rules do not know; off by default.
    assistant_allow_remote_llm: bool = False

    @property
    def is_dev_secret(self) -> bool:
        return self.jwt_secret.get_secret_value().startswith("dev-only")


@lru_cache
def get_settings() -> Settings:
    return Settings()
