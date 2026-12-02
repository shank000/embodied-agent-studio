from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from server.lab_reference_discovery import (
    SCHEMA_VERSION,
    SOURCES,
    read_discovery,
    read_public_references,
    refresh_if_due,
)


class PublicReferenceDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.references = self.root / 'references.json'
        self.cache = self.root / 'discovery.json'
        self.references.write_text(json.dumps({
            'schema_version': 'tieract-public-references-v1',
            'verified_at': '2026-11-08',
            'groups': [{'benchmark': 'RoboDojo', 'columns': ['method'], 'rows': [{'method': 'fixture'}]}],
        }), encoding='utf-8')
        self.bodies = {source['url']: (source['id'] + '-v1').encode() for source in SOURCES}

    def tearDown(self):
        self.directory.cleanup()

    def fetcher(self, url, headers, timeout):
        return {'status': 200, 'headers': {'ETag': '"fixture"'}, 'body': self.bodies[url]}

    def test_baseline_unchanged_change_and_error_are_deduplicated(self):
        first, ran = refresh_if_due(self.references, self.cache, force=True, fetcher=self.fetcher,
                                    now=datetime(2026, 11, 13, tzinfo=timezone.utc))
        self.assertTrue(ran)
        self.assertEqual({item['status'] for item in first['sources']}, {'baseline'})
        self.assertEqual(len({item['id'] for item in first['sources']}), len(SOURCES))
        baseline_sha = {item['id']: item['sha256'] for item in first['sources']}['robodojo-sim']

        second, _ = refresh_if_due(self.references, self.cache, force=True, fetcher=self.fetcher,
                                   now=datetime(2026, 11, 14, tzinfo=timezone.utc))
        self.assertEqual({item['status'] for item in second['sources']}, {'unchanged'})

        changed = SOURCES[0]['url']
        self.bodies[changed] = b'robodojo-v2'
        third, _ = refresh_if_due(self.references, self.cache, force=True, fetcher=self.fetcher,
                                  now=datetime(2026, 11, 15, tzinfo=timezone.utc))
        rows = {item['id']: item for item in third['sources']}
        self.assertEqual(rows['robodojo-sim']['status'], 'changed')
        self.assertEqual(rows['robodojo-sim']['previous_sha256'], baseline_sha)
        self.assertNotEqual(rows['robodojo-sim']['previous_sha256'], rows['robodojo-sim']['sha256'])
        self.assertEqual(rows['libero-openpi']['status'], 'unchanged')
        self.assertEqual(len(rows), len(SOURCES))

        def failing(url, headers, timeout):
            if url == SOURCES[0]['url']:
                raise OSError('fixture offline')
            return self.fetcher(url, headers, timeout)

        before = rows['robodojo-sim']['sha256']
        fourth, _ = refresh_if_due(self.references, self.cache, force=True, fetcher=failing,
                                   now=datetime(2026, 11, 16, tzinfo=timezone.utc))
        failed = {item['id']: item for item in fourth['sources']}
        self.assertEqual(failed['robodojo-sim']['status'], 'error')
        self.assertEqual(failed['robodojo-sim']['sha256'], before)
        self.assertIn('offline', failed['robodojo-sim']['error'])
        self.assertEqual(failed['libero-openpi']['status'], 'unchanged')

    def test_not_checked_and_failure_cache_never_replace_reference_groups(self):
        empty = read_discovery(self.cache)
        self.assertEqual(empty['status'], 'not_checked')
        self.assertEqual(empty['sources'], [])

        def failing(url, headers, timeout):
            raise OSError('offline')

        refresh_if_due(self.references, self.cache, force=True, fetcher=failing)
        payload = read_public_references(self.references, self.cache)
        self.assertEqual(payload['schema_version'], 'tieract-public-references-v1')
        self.assertEqual(payload['groups'][0]['rows'][0]['method'], 'fixture')
        self.assertEqual(payload['discovery']['schema_version'], SCHEMA_VERSION)
        self.assertEqual(payload['discovery']['status'], 'ready')
        self.assertEqual({item['status'] for item in payload['discovery']['sources']}, {'error'})


if __name__ == '__main__':
    unittest.main()
