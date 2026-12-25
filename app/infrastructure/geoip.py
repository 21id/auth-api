"""City/country lookup in a local MaxMind-format database. No network calls."""

import logging
from pathlib import Path
from typing import Any

import maxminddb

logger = logging.getLogger(__name__)


def _name(record: Any) -> str | None:  # noqa: ANN401 - raw database record
    names = record.get("names") if isinstance(record, dict) else None
    value = names.get("en") if isinstance(names, dict) else None
    return value if isinstance(value, str) else None


class GeoIP:
    """Without a readable database every location is unknown."""

    def __init__(self, path: str = "") -> None:
        self._reader: maxminddb.Reader | None = None
        if not path:
            return
        if not Path(path).is_file():
            logger.warning("GeoIP database not found; locations will be unknown")
            return
        try:
            self._reader = maxminddb.open_database(path)
        except OSError, maxminddb.InvalidDatabaseError:
            logger.warning("GeoIP database unreadable; locations will be unknown")

    def locate(self, ip: str) -> tuple[str | None, str | None]:
        """Return (city, country); either may be None."""
        if self._reader is None or not ip:
            return None, None
        try:
            record = self._reader.get(ip)
        except ValueError, maxminddb.InvalidDatabaseError:
            return None, None
        if not isinstance(record, dict):
            return None, None
        return _name(record.get("city")), _name(record.get("country"))
