from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class DocumentsConfig(AppConfig):
    name = "documents"

    verbose_name = _("Documents")

    def ready(self) -> None:
        from documents.signals import document_consumption_finished
        from documents.signals import document_updated
        from documents.signals.handlers import add_inbox_tags
        from documents.signals.handlers import add_or_update_document_in_llm_index
        from documents.signals.handlers import add_to_index
        from documents.signals.handlers import run_workflows_added
        from documents.signals.handlers import run_workflows_updated
        from documents.signals.handlers import send_websocket_document_updated
        from documents.signals.handlers import set_correspondent
        from documents.signals.handlers import set_document_type
        from documents.signals.handlers import set_storage_path
        from documents.signals.handlers import set_tags

        document_consumption_finished.connect(add_inbox_tags)
        document_consumption_finished.connect(set_correspondent)
        document_consumption_finished.connect(set_document_type)
        document_consumption_finished.connect(set_tags)
        document_consumption_finished.connect(set_storage_path)
        document_consumption_finished.connect(add_to_index)
        document_consumption_finished.connect(run_workflows_added)
        document_consumption_finished.connect(add_or_update_document_in_llm_index)
        document_updated.connect(run_workflows_updated)
        document_updated.connect(send_websocket_document_updated)

        import documents.schema  # noqa: F401

        # Queue search vector backfill on startup (if PostgreSQL FTS is active)
        self._schedule_search_vector_backfill()

        AppConfig.ready(self)

    @staticmethod
    def _schedule_search_vector_backfill():
        """Schedule one-shot backfill of search_vector for existing documents."""
        import os

        from django.conf import settings

        # Only backfill when using PostgreSQL FTS backend
        if "django.contrib.postgres" not in settings.INSTALLED_APPS:
            return
        if getattr(settings, "SEARCH_BACKEND", "auto") == "whoosh":
            return

        # Avoid scheduling during migrations or management commands
        if os.environ.get("PAPERLESS_SKIP_BACKFILL"):
            return

        try:
            from documents.tasks import backfill_search_vectors

            # Delay the task to let the app fully start
            backfill_search_vectors.apply_async(countdown=30)
        except Exception:
            pass  # Celery may not be available (e.g. during tests)
