import asyncio
import json
import unittest
from unittest.mock import MagicMock, patch

from services import api


async def request_patch(path, body):
    messages = []

    async def receive():
        return {'type': 'http.request', 'body': json.dumps(body).encode()}

    async def send(message):
        messages.append(message)

    await api.app({
        'type': 'http', 'method': 'PATCH', 'path': path, 'query_string': b'',
        'headers': [(b'content-type', b'application/json')],
    }, receive, send)
    return messages[0]['status'], json.loads(messages[-1]['body'])


class ApiPatchTests(unittest.TestCase):
    def setUp(self):
        async def run_sync(function, *args):
            return function(*args)

        self.enterContext(patch('anyio.to_thread.run_sync', side_effect=run_sync))
        self.enterContext(patch.dict(api.app.dependency_overrides, {api.authenticate: lambda: None}))
        database = self.enterContext(patch.object(api, 'database'))
        self.conn = MagicMock()
        database.return_value.__enter__.return_value = self.conn

    def test_patch_description_without_requiring_name(self):
        expected = {'id': 'is-1', 'name': 'Customer portal', 'description': 'Public website'}
        self.conn.execute.return_value.fetchone.return_value = expected

        status, response = asyncio.run(request_patch('/v1/information-systems/is-1', {
            'description': 'Public website',
        }))

        self.assertEqual((status, response), (200, expected))
        self.assertEqual(self.conn.execute.call_args.args[1], (None, True, 'Public website', 'is-1'))

    def test_patch_name_preserves_omitted_description_but_null_clears(self):
        self.conn.execute.return_value.fetchone.return_value = {'id': 'is-1'}
        for body, expected in (
            ({'name': 'Billing'}, ('Billing', False, None, 'is-1')),
            ({'description': None}, (None, True, None, 'is-1')),
        ):
            with self.subTest(body=body):
                status, _ = asyncio.run(request_patch('/v1/information-systems/is-1', body))
                self.assertEqual(status, 200)
                self.assertEqual(self.conn.execute.call_args.args[1], expected)

    def test_patch_hostname_and_system_independently(self):
        self.conn.execute.return_value.fetchone.return_value = {'id': 'srv-1'}
        for body, expected_args, expected_statements in (
            ({'hostname': 'app-1'}, ('app-1', None, 'srv-1'), 1),
            ({'isId': 'is-2'}, (None, 'is-2', 'srv-1'), 2),
        ):
            with self.subTest(body=body):
                self.conn.execute.reset_mock()
                status, _ = asyncio.run(request_patch('/v1/servers/srv-1', body))
                self.assertEqual(status, 200)
                self.assertEqual(self.conn.execute.call_count, expected_statements)
                self.assertEqual(self.conn.execute.call_args.args[1], expected_args)

    def test_empty_unknown_and_null_required_fields_are_rejected(self):
        for body in ({}, {'unexpected': 'test'}, {'hostname': None}, {'isId': ''}):
            with self.subTest(body=body):
                status, response = asyncio.run(request_patch('/v1/servers/srv-1', body))
                self.assertEqual(status, 400)
                self.assertEqual(response['error']['code'], 'validation_error')
        self.conn.execute.assert_not_called()

    def test_missing_target_returns_not_found(self):
        self.conn.execute.return_value.fetchone.return_value = None
        status, response = asyncio.run(request_patch('/v1/servers/srv-1', {'hostname': 'app-1'}))
        self.assertEqual(status, 404)
        self.assertEqual(response['error']['code'], 'not_found')
