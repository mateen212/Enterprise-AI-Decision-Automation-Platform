
import math
from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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
        alias="JWT_SECRET_KEY",
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-fA-F]{64}$",
    )

    jwt_access_token_expire_minutes: int = Field(
        default=30,
        alias="JWT_ACCESS_TOKEN_EXPIRE_MINUTES",
        ge=5,
        le=1440,
    )

    @model_validator(mode="after")
    def validate_security_settings(self):
        secret_bytes = bytes.fromhex(self.jwt_secret_key)

        if len(set(secret_bytes)) < 16:
            raise ValueError(
                "JWT_SECRET_KEY must contain at least 16 distinct bytes."
            )

        frequencies = {
            value: secret_bytes.count(value)
            for value in set(secret_bytes)
        }
        entropy = -sum(
            (count / len(secret_bytes)) * math.log2(count / len(secret_bytes))
            for count in frequencies.values()
        )

        if entropy < 4.0:
            raise ValueError(
                "JWT_SECRET_KEY has insufficient byte entropy."
            )

        for period in range(1, len(secret_bytes) // 2 + 1):
            if len(secret_bytes) % period == 0 and secret_bytes == (
                secret_bytes[:period] * (len(secret_bytes) // period)
            ):
                raise ValueError(
                    "JWT_SECRET_KEY must not contain a repeated pattern."
                )

        if all(
            value == (secret_bytes[0] + index) % 256
            for index, value in enumerate(secret_bytes)
        ) or all(
            value == (secret_bytes[0] - index) % 256
            for index, value in enumerate(secret_bytes)
        ):
            raise ValueError(
                "JWT_SECRET_KEY must not contain a sequential pattern."
            )

        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
