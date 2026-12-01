# Copyright 2025 openGemini Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""
unit tests of the async client, a mocked transport is used so no cluster is required
"""

import asyncio
import gzip
import time
import unittest
from datetime import datetime, timedelta

import httpx
from requests import HTTPError

from opengemini_client import models
from opengemini_client.async_client_impl import AsyncOpenGeminiDBClient

QUERY_RESULT = {
    "results": [
        {
            "statement_id": 0,
            "series": [
                {
                    "name": "m0",
                    "columns": ["time", "value"],
                    "values": [["2024-01-01T00:00:00Z", 1.5]],
                }
            ],
        }
    ]
}


def _new_client(handler, **kwargs):
    cfg = models.Config(
        address=[models.Address(host='127.0.0.1', port=8086)],
        timeout=timedelta(seconds=30),
        connection_timeout=timedelta(seconds=10),
        grpc_config=models.GrpcConfig(address=[models.Address(host='127.0.0.1', port=8305)]),
        **kwargs
    )
    return AsyncOpenGeminiDBClient(cfg, transport=httpx.MockTransport(handler))


class AsyncQueryTest(unittest.IsolatedAsyncioTestCase):

    async def test_query_success(self):
        requests = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, json=QUERY_RESULT)

        async with _new_client(handler) as cli:
            qr = await cli.query(models.Query(database='db0', command='select * from m0',
                                              retention_policy='rp0'))

        self.assertIsNone(qr.error)
        self.assertEqual(len(qr.results), 1)
        self.assertEqual(qr.results[0].series[0].name, 'm0')
        self.assertEqual(qr.results[0].series[0].values, [['2024-01-01T00:00:00Z', 1.5]])

        self.assertEqual(len(requests), 1)
        request = requests[0]
        self.assertEqual(request.method, 'GET')
        self.assertEqual(request.url.path, '/query')
        self.assertEqual(request.url.params['db'], 'db0')
        self.assertEqual(request.url.params['q'], 'select * from m0')
        self.assertEqual(request.url.params['rp'], 'rp0')
        self.assertNotIn('epoch', request.url.params)

    async def test_query_with_precision(self):
        requests = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, json=QUERY_RESULT)

        async with _new_client(handler) as cli:
            await cli.query(models.Query(database='db0', command='select * from m0',
                                         retention_policy='rp0',
                                         precision=models.Precision.PrecisionSecond))

        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].url.params['epoch'], 's')

    async def test_query_http_error(self):
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, text='error parsing query')

        async with _new_client(handler) as cli:
            with self.assertRaises(HTTPError) as ctx:
                await cli.query(models.Query(database='db0', command='bad sql', retention_policy=''))
        self.assertIn('400', str(ctx.exception))
        self.assertIn('error parsing query', str(ctx.exception))

    async def test_query_result_error(self):
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"results": [{"error": "database not found"}]})

        async with _new_client(handler) as cli:
            qr = await cli.query(models.Query(database='nope', command='show measurements',
                                              retention_policy=''))
        self.assertEqual(qr.results[0].error, 'database not found')

    async def test_write_gzip(self):
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured['headers'] = request.headers
            captured['body'] = request.content
            return httpx.Response(204)

        point = models.Point(measurement='m0', precision=models.Precision.PrecisionSecond,
                             fields={'x': 1.0}, tags={'a': 'ax'},
                             timestamp=datetime.now())
        async with _new_client(handler, gzip_enabled=True) as cli:
            await cli.write_batch_points('db0', models.BatchPoints(points=[point]))

        self.assertEqual(captured['headers']['content-encoding'], 'gzip')
        self.assertEqual(captured['headers']['accept-encoding'], 'gzip')
        self.assertIn(b'm0,a=ax x=1.0', gzip.decompress(captured['body']))

    async def test_basic_auth_header(self):
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured[request.url.path] = request.headers.get('authorization')
            if request.url.path == '/ping':
                return httpx.Response(204)
            return httpx.Response(200, json=QUERY_RESULT)

        auth = models.AuthConfig(auth_type=models.AuthType.PASSWORD, username='u', password='p')
        async with _new_client(handler, auth_config=auth) as cli:
            await cli.query(models.Query(database='db0', command='show databases', retention_policy=''))
            await cli.ping(0)

        self.assertTrue(captured['/query'].startswith('Basic '))
        self.assertIsNone(captured['/ping'])

    async def test_ping_failure(self):
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text='')

        async with _new_client(handler) as cli:
            with self.assertRaises(HTTPError):
                await cli.ping(0)

    async def test_endpoint_round_robin(self):
        hosts = []

        def handler(request: httpx.Request) -> httpx.Response:
            hosts.append(request.url.host)
            return httpx.Response(200, json=QUERY_RESULT)

        cfg = models.Config(address=[models.Address(host='4.4.4.4', port=8086),
                                     models.Address(host='5.5.5.5', port=8086)])
        async with AsyncOpenGeminiDBClient(cfg, transport=httpx.MockTransport(handler)) as cli:
            for _ in range(4):
                await cli.query(models.Query(database='db0', command='show databases', retention_policy=''))

        self.assertEqual(hosts, ['4.4.4.4', '5.5.5.5', '4.4.4.4', '5.5.5.5'])

    async def test_concurrent_queries_do_not_block_each_other(self):
        async def handler(_request: httpx.Request) -> httpx.Response:
            await asyncio.sleep(0.2)
            return httpx.Response(200, json=QUERY_RESULT)

        async with _new_client(handler) as cli:
            started = time.monotonic()
            await asyncio.gather(*[
                cli.query(models.Query(database='db0', command='show databases', retention_policy=''))
                for _ in range(10)
            ])
            elapsed = time.monotonic() - started

        # 10 x 200ms sequentially would need ~2s, concurrently it should be close to 200ms
        self.assertLess(elapsed, 1.0)

    async def test_index_out_of_range(self):
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(204)

        async with _new_client(handler) as cli:
            with self.assertRaises(ValueError):
                await cli.ping(3)

    async def test_default_transport_construction(self):
        cfg = models.Config(address=[models.Address(host='127.0.0.1', port=8086)])
        async with AsyncOpenGeminiDBClient(cfg):
            pass


if __name__ == '__main__':
    unittest.main()
