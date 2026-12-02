import datetime as dt
import os
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from aws.handler import execute
from aws.service_scope import classify_services


class SharedRouteCollectionTests(unittest.TestCase):
    def test_worker_archives_movements_for_the_four_groups(self):
        routes = {
            'P600': 'Dublin - Drogheda/Dundalk',
            'A118': 'Dublin - Belfast',
            'A908': 'Dublin - Sligo',
            'A408': 'Dublin - Limerick',
        }
        index = {
            'routes': {
                code: {'route_short_name': 'rail', 'route_long_name': route}
                for code, route in routes.items()
            },
            'trips': {
                code: {'route_id': code, 'trip_short_name': code, 'service_id': 'daily'}
                for code in routes
            },
            'calendar': {},
            'exceptions': {'daily': {'20261201': '1'}},
            'sha256': 'timetable',
        }
        date = '01 Dec 2026'

        def archive(_s3, _bucket, _prefix, _source, url):
            request = urlsplit(url)
            method = request.path.rsplit('/', 1)[-1]
            if method == 'getCurrentTrainsXML':
                root, codes = 'ArrayOfObjTrainPositions', routes
            elif method == 'getCurrentTrainsXML_WithTrainType':
                root, codes = 'ArrayOfObjTrainPositions', ['E100']
            elif method == 'getStationDataByCodeXML_WithNumMins':
                root, codes = 'ArrayOfObjStationData', []
            else:
                root, codes = 'ArrayOfObjTrainMovements', parse_qs(request.query)['TrainId']
            body = ''.join(
                f'<row><TrainCode>{code}</TrainCode><TrainDate>{date}</TrainDate>'
                '<LocationCode>NSJ</LocationCode><LocationType>T</LocationType>'
                '<Departure>12:01:00</Departure></row>'
                for code in codes
            )
            return {'url': url, 'error': None, 'finished': now, 'raw_key': url}, f'<{root}>{body}</{root}>'.encode()

        now = dt.datetime(2026, 12, 1, 12, tzinfo=dt.timezone.utc).timestamp()
        env = {
            'BUCKET': 'bucket', 'TABLE': 'table', 'PREFIX': 'week',
            'START': str(now - 60), 'END': str(now + 600),
            'INDEX_KEY': 'index', 'STATIC_CHECKED': str(now),
            'NTA_ENABLED': 'false', 'EXPANDED_COLLECTION': 'true',
        }
        ddb = Mock()
        ddb.get_item.return_value = {}
        context = Mock()
        context.get_remaining_time_in_millis.return_value = 120000
        with (
            patch.dict(os.environ, env),
            patch('aws.handler.time.time', return_value=now),
            patch('aws.handler.get_json', return_value=index),
            patch('aws.handler.optional_json', return_value=None),
            patch('aws.handler.archive_request', side_effect=archive),
            patch('aws.handler.put_json') as write,
        ):
            execute(Mock(), ddb, Mock(), context)

        evidence = {
            args[3]['code']: args[3]
            for args, _ in write.call_args_list
            if '/service-evidence/' in args[2]
        }
        self.assertEqual(
            {code: value['service_group'] for code, value in evidence.items()},
            {'E100': 'dart', 'P600': 'commuter', 'A118': 'enterprise', 'A908': 'sligo'},
        )
        self.assertEqual(evidence['A908']['rows'][0]['departure'], '12:01:00')

    def test_unscheduled_service_uses_endpoints_and_excludes_replacement_bus(self):
        classify = classify_services({'trips': {}})
        row = {
            'traincode': 'P700', 'traindate': '01 Dec 2026',
            'publicmessage': r'P700\n15:50 - Dundalk to Dublin Pearse (4 mins late)\nDeparted Dundalk',
        }
        self.assertEqual(classify(row), 'commuter')
        self.assertIsNone(classify({**row, 'traintype': 'BUS'}))
