"""Add search_vector field with GIN index and auto-update trigger.

The search_vector column enables PostgreSQL native full-text search,
replacing Whoosh for PostgreSQL users. All operations are no-ops on
non-PostgreSQL databases.

Uses CREATE INDEX CONCURRENTLY and non-atomic migration to avoid
table locks on large installations.
"""

from django.db import migrations
from django.db import models


def add_search_vector_column(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        'ALTER TABLE "documents_document" ADD COLUMN "search_vector" tsvector NULL;',
    )


def drop_search_vector_column(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        'ALTER TABLE "documents_document" DROP COLUMN IF EXISTS "search_vector";',
    )


def create_gin_index(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS"
        ' "documents_search_vector_gin"'
        ' ON "documents_document" USING gin ("search_vector");',
    )


def drop_gin_index(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        'DROP INDEX CONCURRENTLY IF EXISTS "documents_search_vector_gin";',
    )


def create_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("""
        CREATE OR REPLACE FUNCTION documents_search_vector_update() RETURNS trigger AS $$
        BEGIN
            NEW.search_vector :=
                setweight(to_tsvector('simple', coalesce(NEW.title, '')), 'A') ||
                setweight(to_tsvector('simple', coalesce(NEW.content, '')), 'D');
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
    """)
    schema_editor.execute("""
        CREATE OR REPLACE TRIGGER documents_search_vector_trigger
            BEFORE INSERT OR UPDATE OF content, title ON documents_document
            FOR EACH ROW EXECUTE FUNCTION documents_search_vector_update();
    """)


def drop_trigger(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        "DROP TRIGGER IF EXISTS documents_search_vector_trigger ON documents_document;",
    )
    schema_editor.execute(
        "DROP FUNCTION IF EXISTS documents_search_vector_update();",
    )


class Migration(migrations.Migration):
    # CREATE INDEX CONCURRENTLY cannot run inside a transaction
    atomic = False

    dependencies = [
        ("documents", "0016_add_trigram_indexes"),
    ]

    operations = [
        # Use SeparateDatabaseAndState so Django's migration state always
        # knows about the field, but the DDL only runs on PostgreSQL.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AddField(
                    model_name="document",
                    name="search_vector",
                    # Use a plain TextField for migration state so this
                    # migration file doesn't require psycopg2 to be imported.
                    # The actual column type (tsvector) is created by the
                    # database_operations RunPython on PostgreSQL only.
                    field=models.Field(null=True, editable=False),
                ),
            ],
            database_operations=[
                migrations.RunPython(add_search_vector_column, drop_search_vector_column),
            ],
        ),
        # GIN index on search_vector (CONCURRENTLY to avoid table lock)
        migrations.RunPython(create_gin_index, drop_gin_index),
        # DB trigger to auto-populate search_vector on INSERT/UPDATE
        migrations.RunPython(create_trigger, drop_trigger),
    ]
