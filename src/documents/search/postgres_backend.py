from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from django.contrib.postgres.search import SearchHeadline
from django.contrib.postgres.search import SearchQuery
from django.contrib.postgres.search import SearchRank
from django.contrib.postgres.search import SearchVector
from django.db import connection
from django.db.models import F
from django.db.models import Q
from django.db.models import Value

from documents.search.base import SearchBackend
from documents.search.base import SearchHit
from documents.search.base import SearchResult

if TYPE_CHECKING:
    from collections.abc import Iterator

    from django.contrib.auth.models import User
    from django.db.models import QuerySet

    from documents.models import Document

logger = logging.getLogger("paperless.search")

# Map API ordering fields to Django model fields
SORT_FIELDS_MAP = {
    "created": "created",
    "modified": "modified",
    "added": "added",
    "title": "title",
    "correspondent__name": "correspondent__name",
    "document_type__name": "document_type__name",
    "archive_serial_number": "archive_serial_number",
    "num_notes": "num_notes",
    "owner": "owner__username",
    "page_count": "page_count",
}

# PostgreSQL FTS config — 'simple' for language-agnostic tokenization
FTS_CONFIG = "simple"


class PostgresSearchBackend(SearchBackend):
    """Full-text search backend using PostgreSQL's native FTS."""

    def search(
        self,
        query_str: str,
        filter_queryset: QuerySet,
        page: int,
        page_size: int,
        ordering: str | None = None,
        user: User | None = None,
    ) -> SearchResult:
        search_query = SearchQuery(
            query_str,
            search_type="websearch",
            config=FTS_CONFIG,
        )

        qs = filter_queryset.filter(search_vector=search_query).annotate(
            search_rank=SearchRank(F("search_vector"), search_query),
            search_headline=SearchHeadline(
                "content",
                search_query,
                config=FTS_CONFIG,
                start_sel='<span class="match">',
                stop_sel="</span>",
                max_fragments=3,
                fragment_delimiter=" ... ",
            ),
        )

        # Apply ordering
        order_field, reverse = self._parse_ordering(ordering)
        if order_field and order_field in SORT_FIELDS_MAP:
            db_field = SORT_FIELDS_MAP[order_field]
            qs = qs.order_by(f"-{db_field}" if reverse else db_field)
        else:
            # Default: sort by relevance
            qs = qs.order_by("-search_rank")

        total_count = qs.count()

        # Get all matching IDs for the "all" field in paginated response
        all_ids = list(qs.values_list("pk", flat=True))

        # Paginate
        offset = self._page_to_offset(page, page_size)
        page_qs = qs[offset : offset + page_size]

        results = list(page_qs)

        # Normalize scores: highest score = 1.0
        max_score = results[0].search_rank if results else 1.0
        if max_score == 0:
            max_score = 1.0

        # Build note highlights per document (post-query)
        note_highlights = self._get_note_highlights(results, query_str)

        hits = []
        for rank_idx, doc in enumerate(results):
            hits.append(
                SearchHit(
                    doc_id=doc.pk,
                    score=doc.search_rank / max_score,
                    rank=offset + rank_idx,
                    highlights=getattr(doc, "search_headline", "") or "",
                    note_highlights=note_highlights.get(doc.pk, ""),
                ),
            )

        # Spell correction if no results found
        suggested = self._suggest_correction(query_str) if not hits else None

        return SearchResult(
            hits=hits,
            total_count=total_count,
            suggested_correction=suggested,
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
        from documents.models import Document

        try:
            doc = Document.objects.get(pk=doc_id)
        except Document.DoesNotExist:
            return SearchResult()

        content = doc.get_effective_content() or ""
        if not content:
            return SearchResult()

        # Use plain search type with truncated content to find similar documents
        truncated = content[:5000]
        search_query = SearchQuery(truncated, search_type="plain", config=FTS_CONFIG)

        qs = (
            filter_queryset.exclude(pk=doc_id)
            .filter(search_vector=search_query)
            .annotate(search_rank=SearchRank(F("search_vector"), search_query))
            .order_by("-search_rank")
        )

        total_count = qs.count()
        offset = self._page_to_offset(page, page_size)
        page_qs = qs[offset : offset + page_size]

        results = list(page_qs)
        max_score = results[0].search_rank if results else 1.0
        if max_score == 0:
            max_score = 1.0

        hits = [
            SearchHit(
                doc_id=d.pk,
                score=d.search_rank / max_score,
                rank=offset + idx,
            )
            for idx, d in enumerate(results)
        ]

        return SearchResult(hits=hits, total_count=total_count)

    def autocomplete(
        self,
        term: str,
        limit: int = 10,
        user: User | None = None,
    ) -> list[str]:
        safe_term = term.strip()
        if not safe_term:
            return []

        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT word FROM ts_stat(
                    'SELECT search_vector FROM documents_document
                     WHERE search_vector IS NOT NULL'
                )
                WHERE word LIKE %s
                ORDER BY nentry DESC, ndoc DESC
                LIMIT %s
                """,
                [f"{safe_term.lower()}%", limit],
            )
            return [row[0] for row in cursor.fetchall()]

    def update_document(self, document: Document) -> None:
        """Update search_vector for a document including related fields.

        Uses get_effective_content() to pick up the latest version's content
        for root documents that have versions.
        """
        from documents.models import Document as DocModel

        tags_text = " ".join(t.name for t in document.tags.all())
        notes_text = " ".join(n.note for n in document.notes.all())
        custom_fields_text = " ".join(
            str(cf) for cf in document.custom_fields.all()
        )
        correspondent_name = (
            document.correspondent.name if document.correspondent else ""
        )
        doc_type_name = (
            document.document_type.name if document.document_type else ""
        )

        # Use effective content (latest version's content for root documents)
        content = document.get_effective_content() or ""

        vector = (
            SearchVector(Value(document.title), config=FTS_CONFIG, weight="A")
            + SearchVector(
                Value(correspondent_name),
                config=FTS_CONFIG,
                weight="B",
            )
            + SearchVector(Value(tags_text), config=FTS_CONFIG, weight="B")
            + SearchVector(Value(doc_type_name), config=FTS_CONFIG, weight="C")
            + SearchVector(Value(content), config=FTS_CONFIG, weight="D")
            + SearchVector(Value(notes_text), config=FTS_CONFIG, weight="D")
            + SearchVector(
                Value(custom_fields_text),
                config=FTS_CONFIG,
                weight="D",
            )
        )

        DocModel.objects.filter(pk=document.pk).update(search_vector=vector)

    def remove_document(self, document_id: int) -> None:
        # search_vector is a column on the document row — deleted with the row.
        pass

    def rebuild_index(
        self,
        documents: Iterator[Document] | None = None,
        progress_callback=None,
    ) -> None:
        if documents is not None:
            doc_list = list(documents)
            total = len(doc_list)
            for idx, doc in enumerate(doc_list):
                self.update_document(doc)
                if progress_callback:
                    progress_callback(idx + 1, total)
        else:
            self._bulk_rebuild(progress_callback)

    def optimize(self) -> None:
        # PostgreSQL GIN indexes are maintained by VACUUM. No action needed.
        pass

    def _bulk_rebuild(self, progress_callback=None) -> None:
        """Batch-update search_vector for all root documents."""
        from documents.models import Document

        batch_size = 1000
        total = Document.objects.filter(root_document__isnull=True).count()
        processed = 0

        last_pk = 0
        while True:
            batch = list(
                Document.objects.filter(
                    root_document__isnull=True,
                    pk__gt=last_pk,
                )
                .select_related("correspondent", "document_type")
                .prefetch_related("tags", "notes", "custom_fields")
                .order_by("pk")[:batch_size],
            )
            if not batch:
                break

            for doc in batch:
                self.update_document(doc)

            last_pk = batch[-1].pk
            processed += len(batch)
            if progress_callback:
                progress_callback(processed, total)

    def _get_note_highlights(self, documents, query_str: str) -> dict[int, str]:
        """Generate highlighted note text for a list of documents."""
        from documents.models import Note

        if not documents:
            return {}

        doc_ids = [d.pk for d in documents]
        notes_by_doc = {}
        for note in Note.objects.filter(document_id__in=doc_ids):
            notes_by_doc.setdefault(note.document_id, []).append(note.note)

        result = {}
        for doc_id, note_texts in notes_by_doc.items():
            combined = " ".join(note_texts)
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT ts_headline(%s, %s, websearch_to_tsquery(%s, %s),
                        'StartSel="<span class=match>", StopSel="</span>", '
                        'MaxFragments=2, FragmentDelimiter=" ... "')
                    """,
                    [FTS_CONFIG, combined, FTS_CONFIG, query_str],
                )
                row = cursor.fetchone()
                if row and row[0]:
                    result[doc_id] = row[0]

        return result

    def _suggest_correction(self, query_str: str) -> str | None:
        """Use pg_trgm similarity to suggest spelling corrections."""
        words = query_str.split()
        if not words:
            return None

        corrected_words = []
        changed = False

        for word in words:
            if word.upper() in ("AND", "OR", "NOT") or ":" in word:
                corrected_words.append(word)
                continue

            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT word
                    FROM ts_stat(
                        'SELECT search_vector FROM documents_document
                         WHERE search_vector IS NOT NULL'
                    )
                    WHERE similarity(word, %s) > 0.3
                    ORDER BY similarity(word, %s) DESC
                    LIMIT 1
                    """,
                    [word.lower(), word.lower()],
                )
                row = cursor.fetchone()
                if row and row[0] != word.lower():
                    corrected_words.append(row[0])
                    changed = True
                else:
                    corrected_words.append(word)

        return " ".join(corrected_words) if changed else None
