"""Add pg_trgm GIN indexes on content and title for fast icontains queries.

Uses CREATE INDEX CONCURRENTLY to avoid locking the table during creation.
All operations are no-ops on non-PostgreSQL databases.
"""

from django.db import migrations


def create_trigram_extension(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm;")


def drop_trigram_extension(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("DROP EXTENSION IF EXISTS pg_trgm;")


def create_content_trgm_index(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        'CREATE INDEX CONCURRENTLY IF NOT EXISTS "documents_document_content_trgm"'
        ' ON "documents_document" USING gin ("content" gin_trgm_ops);',
    )


def drop_content_trgm_index(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        'DROP INDEX CONCURRENTLY IF EXISTS "documents_document_content_trgm";',
    )


def create_title_trgm_index(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        'CREATE INDEX CONCURRENTLY IF NOT EXISTS "documents_document_title_trgm"'
        ' ON "documents_document" USING gin ("title" gin_trgm_ops);',
    )


def drop_title_trgm_index(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        'DROP INDEX CONCURRENTLY IF EXISTS "documents_document_title_trgm";',
    )


class Migration(migrations.Migration):
    # CREATE INDEX CONCURRENTLY cannot run inside a transaction
    atomic = False

    dependencies = [
        ("documents", "0015_document_version_index_and_more"),
    ]

    operations = [
        migrations.RunPython(create_trigram_extension, drop_trigram_extension),
        migrations.RunPython(create_content_trgm_index, drop_content_trgm_index),
        migrations.RunPython(create_title_trgm_index, drop_title_trgm_index),
    ]
