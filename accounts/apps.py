from django.apps import AppConfig


def _enable_sqlite_wal(sender, connection, **kwargs):
    """Enable SQLite Write-Ahead Logging (WAL) mode for better concurrency."""
    if connection.vendor == 'sqlite':
        with connection.cursor() as cursor:
            cursor.execute('PRAGMA journal_mode=WAL;')
            cursor.execute('PRAGMA synchronous=NORMAL;')


class AccountsConfig(AppConfig):
    name = 'accounts'

    def ready(self):
        from django.db.backends.signals import connection_created
        connection_created.connect(_enable_sqlite_wal, dispatch_uid='baghbaan_sqlite_wal')
