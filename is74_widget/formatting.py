"""Human-readable formatting shared by the CLI and the UI."""

from __future__ import annotations

from datetime import datetime


def describe_access_end(value: str | None, *, now: datetime | None = None) -> str:
    """Format ACCESS_END as a human-readable remaining lifetime."""
    if not value:
        return "Срок действия токена неизвестен."
    try:
        end = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return f"Токен действует до {value}."

    delta = end - (now or datetime.now())
    seconds = delta.total_seconds()
    if seconds <= 0:
        return f"Токен истёк ({value})."
    if seconds < 3600:
        return f"Токен действует до {value} (осталось {int(seconds // 60)} мин)."
    if seconds < 48 * 3600:
        return f"Токен действует до {value} (осталось {int(seconds // 3600)} ч)."
    return f"Токен действует до {value} (осталось {delta.days} дн)."
