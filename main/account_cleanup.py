"""
Clean up rows in tables Django doesn't know about that still point at auth_user.

Django cascades deletes in Python, not in the database, so it only clears rows
for models in INSTALLED_APPS. Tables left behind by apps that are gone (e.g. the
old `splitwise_*` tables) keep a plain FK to auth_user, and Postgres then
refuses to delete the user. This finds those FKs and clears them first.
"""
import logging

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import connection

logger = logging.getLogger(__name__)

_FK_QUERY = """
    SELECT cl.relname, att.attname, att.attnotnull
    FROM pg_constraint con
    JOIN pg_class cl ON cl.oid = con.conrelid
    JOIN pg_namespace ns ON ns.oid = cl.relnamespace
    JOIN pg_attribute att
      ON att.attrelid = con.conrelid AND att.attnum = con.conkey[1]
    WHERE con.contype = 'f'
      AND con.confrelid = %s::regclass
      AND array_length(con.conkey, 1) = 1
      AND ns.nspname = current_schema()
"""


def _managed_tables():
    return {m._meta.db_table for m in apps.get_models(include_auto_created=True)}


def unmanaged_user_references():
    """(table, column, not_null) for FKs to the user table from tables with no Django model."""
    user_table = get_user_model()._meta.db_table
    with connection.cursor() as cursor:
        cursor.execute(_FK_QUERY, [user_table])
        rows = cursor.fetchall()
    managed = _managed_tables()
    return [(table, column, not_null) for table, column, not_null in rows if table not in managed]


def clear_unmanaged_user_references(user):
    """Delete (NOT NULL FK) or null out (nullable FK) rows in unmanaged tables that reference `user`."""
    if connection.vendor != 'postgresql':
        return
    qn = connection.ops.quote_name
    with connection.cursor() as cursor:
        for table, column, not_null in unmanaged_user_references():
            if not_null:
                sql = f'DELETE FROM {qn(table)} WHERE {qn(column)} = %s'
            else:
                sql = f'UPDATE {qn(table)} SET {qn(column)} = NULL WHERE {qn(column)} = %s'
            cursor.execute(sql, [user.pk])
            if cursor.rowcount:
                logger.info('Account delete: cleared %s row(s) in unmanaged table %s.%s for user %s',
                            cursor.rowcount, table, column, user.pk)
