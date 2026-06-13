from pydantic_settings import BaseSettings, SettingsConfigDict


class ChannelServiceSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    CRM_BASE_URL: str = "http://localhost:8000"

    # Simulated delivery behaviour
    DELIVERY_SUCCESS_RATE: float = 0.90  # 90 % of messages reach the recipient
    OPEN_RATE: float = 0.60
    READ_RATE: float = 0.50
    CLICK_RATE: float = 0.20

    # Simulated latency ranges (seconds)
    SEND_DELAY_MIN: float = 0.3
    SEND_DELAY_MAX: float = 1.5
    DELIVER_DELAY_MIN: float = 0.5
    DELIVER_DELAY_MAX: float = 2.0
    ENGAGE_DELAY_MIN: float = 1.0
    ENGAGE_DELAY_MAX: float = 5.0


settings = ChannelServiceSettings()
