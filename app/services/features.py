"""Optional features retained for future editing, disabled unless opted in."""
from app.services.security import env_flag


def metternich_enabled() -> bool:
    return env_flag("METTERNICH_ENABLED", False)
