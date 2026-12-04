"""Load the in-memory indexes at process start so the first request is fast too."""
import logging

from django.db import DatabaseError

logger = logging.getLogger(__name__)


def warm_up() -> None:
    from .services.geocoding import place_index, zip_index
    from .services.stations import get_station_index

    try:
        place_index()
        zip_index()
        n = len(get_station_index().stations)
        logger.info("Warm-up done: %d fuel stations indexed.", n)
    except (OSError, DatabaseError) as exc:  # data not built / DB not migrated yet
        logger.warning("Warm-up skipped: %s", exc)
