"""Send bounded destination requests to the game's serialized CNavigator hook."""
import json
import math
import os
import secrets
import threading
import time
from pathlib import Path


class NativeWaypoint:
    def __init__(self, game_dir):
        root = Path(game_dir)
        self.command_path = root / 'ScrapRouteWaypoint.txt'
        self.status_path = root / 'ScrapRouteWaypointStatus.json'
        self.lock = threading.Lock()

    def status(self):
        try:
            status = json.loads(self.status_path.read_text(encoding='utf-8'))
            if status.get('version') != 1 or not 0 <= time.time() - status['updated_at'] < 3:
                raise ValueError('stale bridge')
            return status
        except (OSError, ValueError, KeyError, TypeError):
            return {'ready': False, 'error': 'Native GPS mod inactive; restart Mad Max after installation'}

    def place(self, destination):
        coordinates = tuple(float(destination[axis]) for axis in ('x', 'y', 'z'))
        if (not all(math.isfinite(value) for value in coordinates)
                or abs(coordinates[0]) > 16384 or abs(coordinates[2]) > 16384
                or not -5000 <= coordinates[1] <= 10000):
            raise ValueError('Destination outside map bounds')
        if not self.lock.acquire(blocking=False):
            raise ValueError('An in-game waypoint is already being set')
        command = None
        try:
            status = self.status()
            if not status.get('ready'):
                raise ValueError(status.get('error') or 'Native GPS mod not ready')
            if status.get('result') in ('queued', 'pending'):
                raise ValueError('The game is still processing a destination')
            pid = status['pid']
            sequence = str(secrets.randbits(63) or 1)
            expires = int(time.time()) + 10
            command = f'1 {pid} {sequence} {expires} ' + ' '.join(format(value, '.9g') for value in coordinates) + '\n'
            temporary = self.command_path.with_suffix('.tmp')
            temporary.write_text(command, encoding='ascii')
            os.replace(temporary, self.command_path)
            deadline = time.monotonic() + 11
            while time.monotonic() < deadline:
                status = self.status()
                if status.get('pid') != pid or not status.get('ready'):
                    raise ValueError('Connection to the GPS mod lost')
                if status.get('sequence') == sequence:
                    result = status.get('result')
                    if result == 'applied':
                        target = status.get('destination', {})
                        if not all(abs(float(target.get(axis, math.inf)) - value) < 0.02
                                   for axis, value in zip(('x', 'y', 'z'), coordinates)):
                            raise ValueError('The game confirmed a different destination')
                        return status
                    if result in ('no_route', 'superseded', 'expired'):
                        messages = {'no_route': 'The game could not find a road route to this destination',
                                    'superseded': 'Destination changed in the game',
                                    'expired': 'The game did not process the destination in time'}
                        raise ValueError(messages[result])
                time.sleep(0.1)
            raise ValueError('No confirmation received from the game')
        finally:
            if command is not None:
                try:
                    if self.command_path.read_text(encoding='ascii') == command:
                        self.command_path.unlink()
                except OSError:
                    pass
            self.lock.release()
