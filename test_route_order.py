import json
import os
import struct
import tempfile
import threading
import urllib.error
import urllib.request
import unittest
from pathlib import Path
from http.server import HTTPServer
from unittest.mock import patch

import scrap_dashboard
from scrap_route import MAGIC, PAYLOAD_START, xor


def write_save(path, remaining, player_x, revision):
    matrix = [1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0., player_x, 0., 0., 1.]
    payload = bytearray(0x20)
    payload.extend(struct.pack('<II16f', 0, 64, *matrix))
    payload.extend(struct.pack('<II', 0, 0xffffffff))
    payload.extend(struct.pack('<7I', 0, 0, 0, 4, 4, 1, 4 * 24))
    for object_id in range(1, 5):
        entry = bytearray(24)
        struct.pack_into('<QB', entry, 0, object_id, 0)
        struct.pack_into('<f', entry, 12, 10. if object_id in remaining else 0.)
        payload.extend(entry)
    decoded = bytearray(PAYLOAD_START)
    struct.pack_into('<I', decoded, 4, MAGIC)
    struct.pack_into('<Q', decoded, 0x10, PAYLOAD_START + len(payload))
    path.write_bytes(xor(decoded + payload))
    os.utime(path, ns=(revision, revision))


class ItineraryTests(unittest.TestCase):
    def test_collection_skip_undo_and_restart_preserve_visit_order(self):
        economy = ([{'Type': 3}], [None] * 4, 4,
                   [{'Position': [float(x), 0., 0.]} for x in (0, 100, 200, 300)])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            save, itinerary, skips = root / 'save.sav', root / 'route.json', root / 'skips.json'
            with patch.object(scrap_dashboard, 'economy_data', return_value=economy), patch.object(scrap_dashboard, 'SKIP_FILE', skips):
                write_save(save, {1, 2, 3, 4}, -1., 1_000_000_000)
                state = scrap_dashboard.RouteState(root, save, 3, itinerary)
                original = state.current()['waypoints']
                self.assertEqual([row['object_id'] for row in original], [1, 2, 3, 4])
                stored_order = json.loads(itinerary.read_text())['uuids']

                # The new checkpoint is beside the END of the itinerary: a fresh
                # nearest-neighbor/TSP plan would incorrectly reverse the route.
                write_save(save, {2, 3, 4}, 301., 2_000_000_000)
                remaining = state.current()['waypoints']
                self.assertEqual([row['uuid'] for row in remaining], stored_order[1:])
                self.assertEqual([row['order'] for row in remaining], [2, 3, 4])
                skipped = state.skip(original[2]['uuid'])
                self.assertEqual([row['object_id'] for row in skipped['waypoints']], [2, 4])
                _, restored = state.undo()
                self.assertEqual([row['object_id'] for row in restored['waypoints']], [2, 3, 4])

                # A collected skipped item must not reappear after undo, and
                # neither disk reload nor another collection may reorder survivors.
                state.skip(original[1]['uuid'])
                write_save(save, {3, 4}, 301., 3_000_000_000)
                _, after_collection = state.undo()
                self.assertEqual([row['object_id'] for row in after_collection['waypoints']], [3, 4])
                restarted = scrap_dashboard.RouteState(root, save, 3, itinerary)
                self.assertEqual([row['uuid'] for row in restarted.current()['waypoints']], stored_order[2:])
                self.assertEqual(json.loads(itinerary.read_text())['uuids'], stored_order)

    def test_open_page_can_skip_after_restart_without_native_write_permission(self):
        economy = ([{'Type': 3}], [None] * 4, 4,
                   [{'Position': [float(x), 0., 0.]} for x in (0, 100, 200, 300)])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            save = root / 'save.sav'
            write_save(save, {1, 2, 3, 4}, -1., 1_000_000_000)
            with patch.object(scrap_dashboard, 'economy_data', return_value=economy), \
                    patch.object(scrap_dashboard, 'SKIP_FILE', root / 'skips.json'), \
                    patch.object(scrap_dashboard, 'LivePosition', return_value=None), \
                    patch.object(scrap_dashboard, 'RoadNetwork', return_value=None):
                state = scrap_dashboard.RouteState(root, save, 3, root / 'itinerary.json')
                original = state.current()['waypoints']
                with HTTPServer(('127.0.0.1', 0), scrap_dashboard.handler(state)) as server:
                    base = f'http://127.0.0.1:{server.server_port}'

                    def post(path, body, origin=None):
                        headers = {'Content-Type': 'application/json',
                                   'X-Waypoint-Token': 'previous-server-instance'}
                        if origin is not None:
                            headers['Origin'] = origin
                        worker = threading.Thread(target=server.handle_request)
                        worker.start()
                        try:
                            request = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers=headers)
                            try:
                                response = urllib.request.urlopen(request, timeout=3)
                            except urllib.error.HTTPError as error:
                                response = error
                            with response:
                                return response.status, json.loads(response.read())
                        finally:
                            worker.join(timeout=3)

                    code, response = post('/api/skip', {'uuid': original[0]['uuid']}, base)
                    self.assertEqual(code, 200)
                    self.assertEqual([row['object_id'] for row in response['route']['waypoints']], [2, 3, 4])
                    code, response = post('/api/back', {}, base)
                    self.assertEqual(code, 200)
                    self.assertEqual([row['object_id'] for row in response['route']['waypoints']], [1, 2, 3, 4])
                    code, _ = post('/api/waypoint', {'uuid': original[0]['uuid']}, base)
                    self.assertEqual(code, 403)
                    code, _ = post('/api/skip', {'uuid': original[0]['uuid']}, 'http://untrusted.invalid')
                    self.assertEqual(code, 403)
                    self.assertEqual(state.current()['skipped_count'], 0)

    def test_scavenging_round_preserves_order_and_isolates_scrap_history(self):
        economy = ([{'Type': 3}], [None] * 4, 4,
                   [{'Position': [float(x), 0., 0.]} for x in (0, 100, 200, 300)])
        points = [{'uuid': f'location-{i}', 'x': i * 100., 'y': 0., 'z': 0.} for i in range(3)]
        source = {'revision': '1', 'source': 'native-map-registry', 'points': points}
        available = True

        def locations():
            if not available:
                raise ValueError('world loading')
            return source

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            save = root / 'save.sav'
            with patch.object(scrap_dashboard, 'economy_data', return_value=economy), \
                    patch.object(scrap_dashboard, 'SKIP_FILE', root / 'skips.json'):
                write_save(save, {1, 2, 3, 4}, -1., 1_000_000_000)
                scrap = scrap_dashboard.RouteState(root, save, 3)
                first_scrap = scrap.current()['waypoints'][0]['uuid']
                scrap_expected = [p['uuid'] for p in scrap.skip(first_scrap)['waypoints']]
                scavenging = scrap_dashboard.RouteState(root, save, 3, location_source=locations)
                initial = [p['uuid'] for p in scavenging.current()['waypoints']]
                scavenging.skip(initial[1])
                source.update(revision='2', points=list(reversed(points)))
                self.assertEqual([p['uuid'] for p in scavenging.current()['waypoints']], [initial[0], initial[2]])
                source.update(revision='3', points=points[1:])
                self.assertEqual([p['uuid'] for p in scavenging.current()['waypoints']], [initial[2]])
                available = False
                with self.assertRaises(ValueError):
                    scavenging.current()
                available = True
                source.update(revision='4', points=list(reversed(points)))
                restarted = scrap_dashboard.RouteState(root, save, 3, location_source=locations)
                self.assertEqual([p['uuid'] for p in restarted.current()['waypoints']], [initial[0], initial[2]])
                restored, route = restarted.undo()
                self.assertEqual(restored, initial[1])
                self.assertEqual([p['uuid'] for p in route['waypoints']], initial)
                restarted_scrap = scrap_dashboard.RouteState(root, save, 3)
                self.assertEqual([p['uuid'] for p in restarted_scrap.current()['waypoints']], scrap_expected)
                self.assertEqual(restarted_scrap.undo()[0], first_scrap)


if __name__ == '__main__':
    unittest.main()
