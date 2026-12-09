import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from db import migrate


class MigrationTests(unittest.TestCase):
    def test_orders_pending_migrations_and_skips_applied_entries(self):
        connection = MagicMock()
        connection.execute.return_value.fetchall.return_value = [{'name': '000.sql'}]
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            for filename, sql in (('002.sql', 'SELECT 2'), ('001.sql', 'SELECT 1'), ('000.sql', 'SELECT 0')):
                (folder / filename).write_text(sql)
            with patch.object(migrate, 'MIGRATIONS', folder):
                migrate.apply_migrations(connection)

        calls = connection.execute.call_args_list
        self.assertIn('pg_advisory_xact_lock', calls[0].args[0])
        self.assertEqual([entry.args[0] for entry in calls if entry.kwargs], ['SELECT 1', 'SELECT 2'])
        self.assertEqual(
            [entry.args[1] for entry in calls if entry.args[0].startswith('INSERT')],
            [('001.sql',), ('002.sql',)],
        )
        connection.transaction.assert_called_once()

    def test_failed_migration_is_not_recorded(self):
        connection = MagicMock()
        connection.execute.side_effect = [None, None, MagicMock(), RuntimeError('broken migration')]
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / '001.sql').write_text('invalid SQL')
            with patch.object(migrate, 'MIGRATIONS', folder):
                with self.assertRaisesRegex(RuntimeError, 'broken migration'):
                    migrate.apply_migrations(connection)

        self.assertEqual(connection.execute.call_count, 4)
        self.assertIs(connection.transaction.return_value.__exit__.call_args.args[0], RuntimeError)
