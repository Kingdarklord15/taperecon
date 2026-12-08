"""Runtime settings, read from environment variables / a local .env file."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    sec_user_agent: str = Field(
        default="",
        description="'Name email' sent as User-Agent to EDGAR (SEC fair-access policy).",
    )
    sec_max_rps: float = Field(default=2.0, gt=0, le=10)
    data_dir: Path = Path("data")
    database_url: str = "postgresql+psycopg://taperecon:taperecon@localhost:5432/taperecon"
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    # Any OpenAI-compatible server running an open-weights model on your own machine:
    # Ollama (http://localhost:11434) or llama.cpp's server (http://localhost:8080). Free.
    local_llm_url: str = "http://localhost:11434"
    # How the server takes a JSON schema: "json_schema" (OpenAI, Ollama) or "json_object"
    # (llama-cpp-python's server, which reads response_format.schema).
    local_llm_schema_mode: str = "json_schema"

    @field_validator("sec_user_agent")
    @classmethod
    def _ua_has_email(cls, v: str) -> str:
        # Empty is allowed at load time (tests, offline work); EdgarClient refuses to run
        # without a valid one.
        if v and "@" not in v:
            raise ValueError("SEC_USER_AGENT must contain a contact email, e.g. 'Name name@x.com'")
        return v

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def sample_dir(self) -> Path:
        return self.data_dir / "sample"

    @property
    def processed_dir(self) -> Path:
        return self.data_dir / "processed"
