"""Runtime settings from EFOOD_* environment variables, or a .env file in the working directory."""

from pathlib import Path

from pydantic import HttpUrl, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EFOOD_", env_file=".env", extra="ignore")

    shop_id: int  # the Sklavenitis branch serving the address; also `restaurant_id` when ordering
    session_id: SecretStr  # logged-in efood session, sent as the `x-core-session-id` header
    # The store's page on the website, opened for the user to check out, e.g.
    # https://www.e-food.gr/delivery/<area>/sklavenitis?user_address=<address id>
    shop_url: HttpUrl
    knowledge_base_path: Path = Path("knowledge_base.json")

    @field_validator("shop_url")
    @classmethod
    def _sklavenitis_on_efood(cls, url: HttpUrl) -> HttpUrl:
        if url.host != "www.e-food.gr" or "sklavenitis" not in (url.path or ""):
            raise ValueError("must be the Sklavenitis store page on https://www.e-food.gr")
        return url
