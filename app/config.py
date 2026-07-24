from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "postgresql+psycopg://settlement:settlement@localhost:5432/settlement"
    database_url_sync: str = "postgresql+psycopg2://settlement:settlement@localhost:5432/settlement"
    decimal_precision: int = 20
    decimal_scale: int = 6
    rounding_method: str = "ROUND_HALF_UP"

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()
