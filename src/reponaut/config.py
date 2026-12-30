"""Load explicit operator settings only. Never read settings from an inspection target."""

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Settings:
    home: str = "~/.reponaut"
    image: str | None = None
    model: str | None = None
    daily_requests: int = 30
    local_only: bool = False
    local_fallback_model: str | None = None
    daily_budget_microusd: int = -1
    hosted_request_microusd: int = 0
    response_tokens: int = 256
    cause_model: str | None = None
    repair_model: str | None = None
    tests_model: str | None = None
    openai_base_url: str | None = None
    timeout: int = 60
    max_output: int = 262144

    @classmethod
    def load(cls, path: Path | None, env: Mapping[str, str] = os.environ) -> "Settings":
        data: dict[str, object] = {}
        if path is not None:
            if not path.is_file() or path.stat().st_size > 16384:
                raise ValueError("Expected a settings file up to 16 KiB")
            data = tomllib.loads(path.read_text(encoding="utf8"))
            if set(data) - set(cls.__dataclass_fields__):
                raise ValueError("Unknown settings key")
        defaults = cls()

        def string(key: str, default: str | None) -> str | None:
            value = env.get("REPONAUT_" + key.upper(), data.get(key, default))
            if value is None:
                return None
            if not isinstance(value, str) or not value.strip() or "\x00" in value:
                raise ValueError(f"Invalid {key} setting")
            return value

        def integer(key: str, default: int, low: int, high: int) -> int:
            value = data.get(key, default)
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"{key} must be an integer between {low} and {high}")
            return value

        local_only = data.get("local_only", False)
        if type(local_only) is not bool:
            raise ValueError("local_only must be a boolean")
        return cls(
            local_only=local_only,
            local_fallback_model=string("local_fallback_model", None),
            daily_budget_microusd=integer("daily_budget_microusd", -1, -1, 10**9),
            hosted_request_microusd=integer("hosted_request_microusd", 0, 0, 10**9),
            response_tokens=integer("response_tokens", 256, 64, 1024),
            home=string("home", defaults.home) or defaults.home,
            image=string("image", None),
            model=string("model", None),
            daily_requests=integer("daily_requests", defaults.daily_requests, 0, 10000),
            cause_model=string("cause_model", None),
            repair_model=string("repair_model", None),
            tests_model=string("tests_model", None),
            openai_base_url=string("openai_base_url", None),
            timeout=integer("timeout", defaults.timeout, 1, 120),
            max_output=integer("max_output", defaults.max_output, 1024, 262144),
        )
