"""Load private settings and reject incomplete or ambiguous configurations."""
from dataclasses import dataclass, field
from pathlib import Path
import os
import re
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent

class ConfigError(ValueError):
    pass

@dataclass(frozen=True)
class Settings:
    token: str = field(repr=False)
    admins: frozenset[int] = field(repr=False)
    viewers: frozenset[int] = field(repr=False)
    root: Path = ROOT
    max_duration: int = 3600


def parse_ids(raw, label, required=False):
    if not raw.strip():
        if required:
            raise ConfigError(f"{label} must contain at least one numeric Telegram user ID.")
        return frozenset()
    parts = [x.strip() for x in raw.split(',')]
    if any(not re.fullmatch(r'[1-9][0-9]{0,19}', x) or int(x) >= 2**52 for x in parts):
        raise ConfigError(f"{label} must contain comma-separated positive Telegram user IDs.")
    return frozenset(map(int, parts))


def load_settings(root=ROOT):
    load_dotenv(root / '.env', override=False)
    token = os.getenv('TELEGRAM_BOT_TOKEN', '').strip()
    if not re.fullmatch(r'[0-9]+:[A-Za-z0-9_-]{20,}', token):
        raise ConfigError('Set a valid TELEGRAM_BOT_TOKEN in .env (from BotFather).')
    admins = parse_ids(os.getenv('WHITELISTED_ADMINS', ''), 'WHITELISTED_ADMINS', True)
    viewers = parse_ids(os.getenv('WHITELISTED_VIEWERS', ''), 'WHITELISTED_VIEWERS')
    if admins & viewers:
        raise ConfigError('An ID must not appear in both role lists.')
    raw = os.getenv("MAX_OBSERVATION_SECONDS", "3600").strip()
    if not re.fullmatch(r"[0-9]{1,4}", raw) or not 5 <= int(raw) <= 3600:
        raise ConfigError("MAX_OBSERVATION_SECONDS must be between 5 and 3600.")
    return Settings(token, admins, viewers, root, int(raw))
