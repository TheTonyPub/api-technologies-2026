import unittest
from unittest.mock import MagicMock, Mock, patch

from db import catalog


class CatalogTests(unittest.TestCase):
    def test_inventory_uses_fallbacks_and_ignores_invalid_and_duplicate_entries(self):
        response = Mock()
        response.json.return_value = [
            {'serverId': 'srv-2'},
            None,
            {'serverId': 'srv-1', 'hostname': 'billing-host', 'isId': 'is-billing'},
            {'serverId': 'srv-1', 'hostname': 'duplicate'},
        ]
        with patch.object(catalog, 'get_with_retry', return_value=response):
            with self.assertLogs(catalog.log, level='WARNING'):
                result = catalog.fetch_catalog()
        self.assertEqual(result, [
            catalog.CatalogServer('srv-1', 'billing-host', 'is-billing'),
            catalog.CatalogServer('srv-2', 'srv-2', 'is-monitoring'),
        ])

    def test_unavailable_or_invalid_inventory_raises(self):
        for result in (None, Mock(**{'json.return_value': {}}), Mock(**{'json.return_value': [None]})):
            with self.subTest(result=result), patch.object(catalog, 'get_with_retry', return_value=result):
                with self.assertRaises(RuntimeError):
                    catalog.fetch_catalog()

    def test_empty_inventory_allows_startup(self):
        response = Mock(**{'json.return_value': []})
        with patch.object(catalog, 'get_with_retry', return_value=response):
            self.assertEqual(catalog.fetch_catalog(), [])
        connection = MagicMock()
        self.assertEqual(catalog.register_servers(connection, []), [])
        connection.cursor.assert_not_called()

    def test_conflicts_keep_operator_data_and_deleted_servers_are_excluded(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.execute.return_value.fetchall.return_value = [{'id': 'srv-2'}]
        servers = [
            catalog.CatalogServer('srv-1', 'old-host', 'is-one'),
            catalog.CatalogServer('srv-2', 'new-host', 'is-one'),
        ]

        self.assertEqual(catalog.register_servers(connection, servers), ['srv-2'])
        insert_systems, insert_servers = cursor.executemany.call_args_list
        self.assertIn('ON CONFLICT (id) DO NOTHING', insert_systems.args[0])
        self.assertEqual(insert_systems.args[1], [('is-one', 'is-one')])
        self.assertIn('ON CONFLICT (id) DO NOTHING', insert_servers.args[0])
        self.assertIn('deleted_at IS NULL', cursor.execute.call_args.args[0])
