from __future__ import annotations

import math
from abc import ABC
from abc import abstractmethod
from dataclasses import dataclass
from dataclasses import field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from django.contrib.auth.models import User
    from django.db.models import QuerySet

    from documents.models import Document


@dataclass
class SearchHit:
    """A single search result with metadata."""

    doc_id: int
    score: float | None = None
    rank: int = 0
    highlights: str = ""
    note_highlights: str = ""

    def __getitem__(self, key: str):
        """Dict-like access for backward compatibility with Whoosh Hit objects."""
        if key == "id":
            return self.doc_id
        raise KeyError(key)


@dataclass
class SearchResult:
    """Encapsulates a page of search results."""

    hits: list[SearchHit] = field(default_factory=list)
    total_count: int = 0
    suggested_correction: str | None = None
    all_ids: list[int] = field(default_factory=list)


class SearchResultPage:
    """Adapter that makes SearchResult work with Django's paginator.

    The UnifiedSearchViewSet feeds this into StandardPagination,
    which expects __len__ (total count) and __getitem__ (slicing).
    """

    def __init__(self, result: SearchResult) -> None:
        self.result = result
        self.suggested_correction = result.suggested_correction
        # Store all IDs for get_all_result_ids()
        self._all_ids = result.all_ids

    def __len__(self) -> int:
        return self.result.total_count

    def __getitem__(self, item: slice) -> list[SearchHit]:
        return self.result.hits

    def values_list(self, field_name: str, flat: bool = False) -> list[int]:
        """Support for get_all_result_ids() in StandardPagination."""
        if field_name == "pk" and flat:
            return self._all_ids
        raise ValueError(f"Unsupported values_list call: {field_name}")


class SearchBackend(ABC):
    """Abstract interface for full-text search backends."""

    @abstractmethod
    def search(
        self,
        query_str: str,
        filter_queryset: QuerySet,
        page: int,
        page_size: int,
        ordering: str | None = None,
        user: User | None = None,
    ) -> SearchResult:
        """Execute a full-text search query.

        Args:
            query_str: The user's search query string.
            filter_queryset: Pre-filtered queryset respecting permissions.
            page: 1-based page number.
            page_size: Number of results per page.
            ordering: Optional sort field (e.g. "-created", "title").
            user: The requesting user (for permission-aware queries).

        Returns:
            SearchResult with hits for the requested page and total count.
        """

    @abstractmethod
    def more_like_this(
        self,
        doc_id: int,
        filter_queryset: QuerySet,
        page: int,
        page_size: int,
        user: User | None = None,
    ) -> SearchResult:
        """Find documents similar to a given document."""

    @abstractmethod
    def autocomplete(
        self,
        term: str,
        limit: int = 10,
        user: User | None = None,
    ) -> list[str]:
        """Return autocomplete suggestions for a search term prefix."""

    @abstractmethod
    def update_document(self, document: Document) -> None:
        """Update the search index for a single document."""

    @abstractmethod
    def remove_document(self, document_id: int) -> None:
        """Remove a document from the search index."""

    @abstractmethod
    def rebuild_index(
        self,
        documents: Iterator[Document] | None = None,
        progress_callback=None,
    ) -> None:
        """Rebuild the entire search index.

        Args:
            documents: Optional iterator of documents. If None, all documents are indexed.
            progress_callback: Optional callable(current, total) for progress reporting.
        """

    @abstractmethod
    def optimize(self) -> None:
        """Optimize the search index (compact, merge segments, etc.)."""

    @staticmethod
    def _parse_ordering(ordering: str | None) -> tuple[str | None, bool]:
        """Parse an ordering string like '-created' into (field, reverse)."""
        if not ordering:
            return None, False
        if ordering.startswith("-"):
            return ordering[1:], True
        return ordering, False

    @staticmethod
    def _page_to_offset(page: int, page_size: int) -> int:
        """Convert 1-based page number to 0-based offset."""
        return (max(1, page) - 1) * page_size
