from django.db import transaction

from documents.management.commands.base import PaperlessCommand
from documents.tasks import index_optimize
from documents.tasks import index_reindex


class Command(PaperlessCommand):
    help = "Manages the document index."

    supports_progress_bar = True
    supports_multiprocessing = False

    def add_arguments(self, parser):
        super().add_arguments(parser)
        parser.add_argument("command", choices=["reindex", "optimize"])
        parser.add_argument(
            "--search-vector-only",
            action="store_true",
            default=False,
            help="Only rebuild PostgreSQL search vectors, skip Whoosh index.",
        )

    def handle(self, *args, **options):
        with transaction.atomic():
            if options["command"] == "reindex":
                if options["search_vector_only"]:
                    from documents.tasks import backfill_search_vectors

                    backfill_search_vectors()
                else:
                    index_reindex(
                        iter_wrapper=lambda docs: self.track(
                            docs,
                            description="Indexing documents...",
                        ),
                    )
            elif options["command"] == "optimize":
                index_optimize()
