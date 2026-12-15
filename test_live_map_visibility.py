import struct
import unittest

from live_map_visibility import _eligible, _registry_projection


def record(identity, flags=0x81, base_type=62, override=-1, force_type=0, visible=2, removed=0):
    data = bytearray(0xD0)
    struct.pack_into('<Q', data, 0x20, identity)
    data[0x1C], data[0x1E], data[0x60] = flags, removed, base_type
    struct.pack_into('<i', data, 0xC4, override)
    data[0xC8], data[0xC9] = force_type, visible
    return data


class MapVisibilityTests(unittest.TestCase):
    def test_presentation_overrides_and_minimap_are_not_scavenging_completion(self):
        high_id = 0x1234567887654321
        rows = [record(high_id), record(2, flags=0x80, override=27),
                record(3, flags=0x80, force_type=62), record(4, force_type=62, visible=0),
                record(5, flags=0x21), record(6, removed=1),
                record(7, base_type=27), record(8)]
        expected = {high_id, 2, 3, 4, 5, 6, 7, 8}
        records = _registry_projection(b''.join(rows), expected)
        visible, scavenging = _eligible(records, expected, expected - {8})
        self.assertEqual(visible, [2, 4, 7, 8, high_id])
        self.assertEqual(scavenging, [4, high_id])

    def test_partial_or_duplicate_registry_cannot_hide_missing_locations(self):
        with self.assertRaises(ValueError):
            _registry_projection(record(17), {17, 18})
        with self.assertRaises(ValueError):
            _registry_projection(record(17) + record(17), {17, 18})
        with self.assertRaises(ValueError):
            _registry_projection(record(17) + record(19), {17, 18})


if __name__ == '__main__':
    unittest.main()
