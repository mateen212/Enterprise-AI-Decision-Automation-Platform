from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
)


PURCHASE_FEATURES = {
    "amount",
    "budget_remaining",
    "category",
    "currency",
    "department",
    "vendor",
}


class TrainingExample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    features: dict[str, StrictStr | StrictInt | StrictFloat]
    label: Literal["low", "elevated"]

    @field_validator("features")
    @classmethod
    def validate_features(cls, value):
        if not value or set(value) - PURCHASE_FEATURES:
            raise ValueError("features contain unsupported purchase fields")
        for item in value.values():
            if isinstance(item, bool):
                raise ValueError("boolean features are not supported")
            if isinstance(item, (int, float)) and not (
                -1e12 < float(item) < 1e12
            ):
                raise ValueError("numeric features must be finite and bounded")
            if isinstance(item, str) and len(item) > 200:
                raise ValueError("categorical features are limited to 200 characters")
        return value


class ModelTrainingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    examples: list[TrainingExample] = Field(min_length=8, max_length=10000)
