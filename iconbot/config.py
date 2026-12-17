"""Settings come from environment variables; camp content comes from camp.toml."""

import os
import tomllib
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    bot_token: str
    db_path: str
    camp_file: str
    assets_dir: str
    reminder_lead_minutes: int
    broadcast_rate: float
    google_credentials_file: str
    google_spreadsheet: str

    @property
    def heartbeat_file(self) -> str:
        return self.db_path + ".heartbeat"


def load_settings() -> Settings:
    rate = float(os.environ.get("BROADCAST_RATE_PER_SECOND", "25"))
    if not 0 < rate <= 30:
        raise SystemExit("BROADCAST_RATE_PER_SECOND must be above 0 and at most 30 (Telegram's limit).")
    return Settings(
        bot_token=os.environ.get("BOT_TOKEN", ""),
        db_path=os.environ.get("DB_PATH", "data/iconbot.db"),
        camp_file=os.environ.get("CAMP_FILE", "camp.toml"),
        assets_dir=os.environ.get("ASSETS_DIR", "assets"),
        reminder_lead_minutes=int(os.environ.get("REMINDER_LEAD_MINUTES", "15")),
        broadcast_rate=rate,
        google_credentials_file=os.environ.get("GOOGLE_CREDENTIALS_FILE", ""),
        google_spreadsheet=os.environ.get("GOOGLE_SPREADSHEET", ""),
    )


def load_camp(path: str) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)
