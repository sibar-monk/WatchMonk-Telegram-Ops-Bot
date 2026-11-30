"""Bounded, shared duration parser. No eval or arbitrary commands."""
import re
from decimal import Decimal

MIN_DURATION = 5
MAX_DURATION = 3600


def valid_duration(value, maximum=MAX_DURATION):
    return type(value) is int and MIN_DURATION <= value <= maximum


def parse_duration(text, maximum=MAX_DURATION):
    match = re.fullmatch(r'([0-9]{1,5}(?:\.[0-9]{1,3})?)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours)?', text.strip().lower())
    if match:
        unit = match[2] or 's'
        multiplier = 3600 if unit.startswith('h') else 60 if unit.startswith('m') else 1
        seconds = Decimal(match[1]) * multiplier
        if seconds == seconds.to_integral_value() and valid_duration(int(seconds), maximum):
            return int(seconds)
    raise ValueError(f'Enter a whole-second duration from 5 to {maximum} seconds (e.g. 90 sec or 5 min).')


def clock_text(seconds):
    seconds = max(0, int(seconds))
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours:02d}:{minutes:02d}:{seconds:02d}' if hours else f'{minutes:02d}:{seconds:02d}'
