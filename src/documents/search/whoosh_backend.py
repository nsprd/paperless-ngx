"""Whoosh search backend — wraps existing documents.index module."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from documents.search.base import SearchBackend
from documents.search.base import SearchHit
from documents.search.base import SearchResult

if TYPE_CHECKING:
    from collections.abc import Iterator

    from django.contrib.auth.models import User
    from django.db.models import QuerySet

    from documents.models import Document

logger = logging.getLogger("paperless.search")


class WhooshSearchBackend(SearchBackend):
    """Search backend that delegates to the existing Whoosh-based index module."""

    def search(
        self,
        query_str: str,
        filter_queryset: QuerySet,
        page: int,
        page_size: int,
        ordering: str | None = None,
        user: User | None = None,
    ) -> SearchResult:
        from documents import index

        with index.open_index_searcher() as searcher:
            query_params = {"query": query_str}
            if ordering:
                query_params["ordering"] = ordering

            delayed = index.DelayedFullTextQuery(
                searcher,
                query_params,
                page_size,
                filter_queryset=filter_queryset,
            )

            # Trigger the search by slicing (this is how DelayedQuery works)
            offset = self._page_to_offset(page, page_size)
            result_page = delayed[offset : offset + page_size]
            total_count = len(delayed)

            hits = self._extract_hits(result_page, delayed, offset)

            # Get all IDs from first page results
            all_ids = []
            if page == 1 and 0 in delayed.saved_results:
                try:
                    all_ids = [
                        searcher.ixreader.stored_fields(doc_num)["id"]
                        for doc_num in delayed.saved_results[0].results.docs()
                    ]
                except Exception:
                    pass

            return SearchResult(
                hits=hits,
                total_count=total_count,
                suggested_correction=delayed.suggested_correction,
                all_ids=all_ids,
            )

    def more_like_this(
        self,
        doc_id: int,
        filter_queryset: QuerySet,
        page: int,
        page_size: int,
        user: User | None = None,
    ) -> SearchResult:
        from documents import index

        with index.open_index_searcher() as searcher:
            query_params = {"more_like_id": str(doc_id)}

            delayed = index.DelayedMoreLikeThisQuery(
                searcher,
                query_params,
                page_size,
                filter_queryset=filter_queryset,
            )

            offset = self._page_to_offset(page, page_size)
            result_page = delayed[offset : offset + page_size]
            total_count = len(delayed)

            hits = self._extract_hits(result_page, delayed, offset)

            return SearchResult(
                hits=hits,
                total_count=total_count,
            )

    def autocomplete(
        self,
        term: str,
        limit: int = 10,
        user: User | None = None,
    ) -> list[str]:
        from documents import index

        ix = index.open_index()
        raw_terms = index.autocomplete(ix, term, limit=limit, user=user)
        return [t.decode("utf-8") if isinstance(t, bytes) else t for t in raw_terms]

    def update_document(self, document: Document) -> None:
        from documents import index

        index.add_or_update_document(document)

    def remove_document(self, document_id: int) -> None:
        from documents import index

        with index.open_index_writer() as writer:
            index.remove_document_by_id(writer, document_id)

    def rebuild_index(
        self,
        documents: Iterator[Document] | None = None,
        progress_callback=None,
    ) -> None:
        from documents import index

        ix = index.open_index(recreate=True)
        with index.open_index_writer(optimize=True) as writer:
            if documents is not None:
                doc_list = list(documents)
                total = len(doc_list)
                for idx, doc in enumerate(doc_list):
                    index.update_document(writer, doc)
                    if progress_callback:
                        progress_callback(idx + 1, total)
            else:
                from documents.models import Document

                qs = (
                    Document.objects.filter(root_document__isnull=True)
                    .select_related("correspondent", "document_type", "storage_path", "owner")
                    .prefetch_related("tags", "notes", "custom_fields")
                    .order_by("pk")
                )
                total = qs.count()
                for idx, doc in enumerate(qs.iterator()):
                    index.update_document(writer, doc)
                    if progress_callback:
                        progress_callback(idx + 1, total)

    def optimize(self) -> None:
        from documents import index

        with index.open_index_writer(optimize=True):
            pass  # commit with optimize=True

    @staticmethod
    def _extract_hits(result_page, delayed, offset: int) -> list[SearchHit]:
        """Convert Whoosh result page into SearchHit objects."""
        hits = []
        if not result_page:
            return hits

        for whoosh_hit in result_page:
            doc_id = whoosh_hit["id"]
            # Whoosh highlights need the document text
            content_hl = whoosh_hit.highlights("content") or ""
            note_hl = whoosh_hit.highlights("notes") or ""

            hits.append(
                SearchHit(
                    doc_id=doc_id,
                    score=whoosh_hit.score,
                    rank=whoosh_hit.rank,
                    highlights=content_hl,
                    note_highlights=note_hl,
                ),
            )

        return hits
