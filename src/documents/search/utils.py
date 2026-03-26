from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from documents.search.base import SearchBackend

logger = logging.getLogger("paperless.search")


def get_search_backend() -> SearchBackend:
    """Return the configured search backend instance (cached)."""
    from django.conf import settings

    backend_setting = getattr(settings, "SEARCH_BACKEND", "auto")

    if backend_setting == "auto":
        if "django.contrib.postgres" in settings.INSTALLED_APPS:
            backend_setting = "postgres"
        else:
            backend_setting = "whoosh"

    if backend_setting == "postgres":
        from documents.search.postgres_backend import PostgresSearchBackend

        logger.debug("Using PostgreSQL FTS search backend")
        return PostgresSearchBackend()
    elif backend_setting == "whoosh":
        from documents.search.whoosh_backend import WhooshSearchBackend

        logger.debug("Using Whoosh search backend")
        return WhooshSearchBackend()
    else:
        msg = f"Unknown search backend: {backend_setting!r}. Use 'auto', 'postgres', or 'whoosh'."
        raise ValueError(msg)
