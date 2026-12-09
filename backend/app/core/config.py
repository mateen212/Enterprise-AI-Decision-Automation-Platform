
from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


DEVELOPMENT_JWT_SECRET = (
    "local-development-only-secret-key-change-before-production"
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        populate_by_name=True,
    )

    app_name: str = "Enterprise AI Decision & Automation Platform"
    app_version: str = "0.3.0"
    environment: str = "development"

    database_url: str = Field(alias="DATABASE_URL")

    sql_echo: bool = False

    allow_tenant_registration: bool = Field(
        default=False,
        alias="ALLOW_TENANT_REGISTRATION",
    )

    jwt_secret_key: str = Field(
        default=DEVELOPMENT_JWT_SECRET,
        alias="JWT_SECRET_KEY",
        min_length=32,
    )

    jwt_access_token_expire_minutes: int = Field(
        default=30,
        alias="JWT_ACCESS_TOKEN_EXPIRE_MINUTES",
        ge=5,
        le=1440,
    )

    @model_validator(mode="after")
    def validate_security_settings(self):
        secret = self.jwt_secret_key.strip().lower()
        weak_placeholders = (
            "replace_with",
            "change-me",
            "change_before",
            "secret-key",
        )

        if (
            any(marker in secret for marker in weak_placeholders)
            or len(set(secret)) < 8
        ):
            raise ValueError(
                "JWT_SECRET_KEY must be a unique, secure random secret."
            )

        if (
            self.environment.lower() in {"production", "prod"}
            and self.jwt_secret_key == DEVELOPMENT_JWT_SECRET
        ):
            raise ValueError(
                "A production JWT_SECRET_KEY must be configured."
            )

        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
