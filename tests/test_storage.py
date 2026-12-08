"""Storage regression tests. Run with: python -m unittest discover -s tests"""
import pathlib
import struct
import tempfile
import unittest
import zlib

from lupa.luajit21 import LuaRuntime

SOURCE = (pathlib.Path(__file__).resolve().parents[1] / "grenade_helper.lua").read_text()
CORE = SOURCE.split('-- >>> storage core', 1)[1].split('-- <<< storage core', 1)[0]
IO = SOURCE.split('local function read_file(path)', 1)[1].split('\nload_spots()', 1)[0]


class StorageTests(unittest.TestCase):
    def setUp(self):
        # Binary strings must not be decoded as UTF-8 by the Python bridge.
        self.lua = LuaRuntime(encoding=None)
        self.lua.execute(b'bit=require("bit"); function vector(x,y,z) return {x=x,y=y,z=z} end')
        self.api = self.lua.execute((CORE + '\nreturn {encode=encode_spots, decode=decode_spots, text=decode_text}').encode())

    def record(self):
        return self.lua.eval(b'''{{map="de_test", grenade="Smoke", throw="Jump", position="A", name="test",
            keys=5, move_time=1.25, pos=vector(-123.45, 0, 999), angles=vector(-12.345,179.999,0)}}''')

    def test_round_trip_and_signed_values(self):
        encoded = self.api[b'encode'](self.record())
        decoded = self.api[b'decode'](encoded)
        spot = decoded[1]
        self.assertEqual(spot[b'name'], b'test')
        self.assertEqual(spot[b'keys'], 5)
        self.assertAlmostEqual(spot[b'move_time'], 1.25)
        self.assertAlmostEqual(spot[b'pos'][b'x'], -123.45)
        self.assertAlmostEqual(spot[b'angles'][b'y'], 179.999)
        self.assertEqual(encoded, self.api[b'encode'](decoded))

    def test_crc32_matches_standard_and_covers_all_bytes(self):
        encoded = self.api[b'encode'](self.record())
        self.assertEqual(encoded[4], 4)
        self.assertEqual(struct.unpack('<I', encoded[-4:])[0], zlib.crc32(encoded[:-4]))
        for index in range(len(encoded)):
            data = bytearray(encoded)
            data[index] ^= 1
            result, reason = self.api[b'decode'](bytes(data))
            self.assertIsNone(result, index)
            self.assertTrue(reason)
        # A corrupted version byte must not turn the checksum into ignored trailing data.
        downgraded = encoded[:4] + b'\x03' + encoded[5:]
        result, reason = self.api[b'decode'](downgraded)
        self.assertIsNone(result)
        self.assertTrue(reason)

    def test_empty_database_and_reject_trailing_bytes(self):
        encoded = self.api[b'encode'](self.lua.table())
        self.assertEqual(struct.unpack('<I', encoded[-4:])[0], zlib.crc32(encoded[:-4]))
        self.assertEqual(len(self.api[b'decode'](encoded)), 0)
        body = encoded[:-4] + b'unexpected'
        corrected_crc = body + struct.pack('<I', zlib.crc32(body))
        result, reason = self.api[b'decode'](corrected_crc)
        self.assertIsNone(result)
        self.assertEqual(reason, b'unexpected trailing data')

    def test_shipped_v3_database_migrates_on_save_with_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'spots.bin'
            original = (pathlib.Path(__file__).resolve().parents[1] / 'grenade_spots.bin').read_bytes()
            self.assertEqual(original[4], 3)
            path.write_bytes(original)
            self.lua.globals()[b'spots_file'] = str(path).encode()
            self.lua.globals()[b'legacy_file'] = str(path.with_suffix('.txt')).encode()
            self.lua.execute(b'client = {notify=function(...) end}; spots = {}; spots_version = 0')
            api = self.lua.execute((CORE + '\nlocal function read_file(path)' + IO +
                                    '\nreturn {save=save_spots, load=load_spots, count=function() return #spots end}').encode())
            api[b'load']()
            count = api[b'count']()
            self.assertGreater(count, 0)
            self.assertTrue(api[b'save']())
            migrated = path.read_bytes()
            self.assertEqual(migrated[4], 4)
            self.assertEqual(len(self.api[b'decode'](migrated)), count)
            self.assertEqual(pathlib.Path(str(path) + '.bak').read_bytes(), original)

    def test_checksum_failure_blocks_save_and_preserves_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'spots.bin'
            corrupt = bytearray(self.api[b'encode'](self.record()))
            corrupt[-5] ^= 1
            path.write_bytes(corrupt)
            self.lua.globals()[b'spots_file'] = str(path).encode()
            self.lua.globals()[b'legacy_file'] = str(path.with_suffix('.txt')).encode()
            self.lua.execute(b'client = {notify=function(...) end}; spots = {}; spots_version = 0')
            api = self.lua.execute((CORE + '\nlocal function read_file(path)' + IO +
                                    '\nreturn {save=save_spots, load=load_spots}').encode())
            api[b'load']()
            self.assertFalse(api[b'save']())
            self.assertEqual(path.read_bytes(), bytes(corrupt))
            self.assertEqual(pathlib.Path(str(path) + '.corrupt').read_bytes(), bytes(corrupt))

    def test_legacy_binary_versions(self):
        strings = [b'de_test', b'Smoke', b'Jump', b'A']
        for version in (1, 2, 3):
            with self.subTest(version=version):
                header = b'GHSP' + struct.pack('<BHI', version, len(strings), 1)
                table = b''.join(struct.pack('<H', len(s)) + s for s in strings)
                record = struct.pack('<HHH', 0, 1, 2)
                if version >= 2:
                    record += struct.pack('<H', 3)
                if version >= 3:
                    record += struct.pack('<BH', 1, 1250)
                record += struct.pack('<iiiiiH', -100, 200, 300, -4000, 5000, 4) + b'name'
                spot = self.api[b'decode'](header + table + record)[1]
                self.assertEqual(spot[b'position'], b'A' if version >= 2 else b'')
                self.assertEqual(spot[b'keys'], 1 if version >= 3 else 0)
                self.assertEqual(spot[b'pos'][b'x'], -1)

    def test_corrupt_and_truncated_data(self):
        encoded = self.api[b'encode'](self.record())
        for data in (b'', b'nope', encoded[:-1], b'GHSP\x05' + encoded[5:]):
            result, reason = self.api[b'decode'](data)
            self.assertIsNone(result)
            self.assertTrue(reason)

    def test_legacy_text_rejects_invalid_numbers(self):
        data = b'de_test|Smoke|1|2|3|4|5|Jump|ok\nde_test|Smoke|1|bad|3|4|5|Jump|bad\n'
        result = self.api[b'text'](data)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[1][b'name'], b'ok')

    def test_saving_and_corruption_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'spots.bin'
            self.lua.globals()[b'spots_file'] = str(path).encode()
            self.lua.globals()[b'legacy_file'] = str(path.with_suffix('.txt')).encode()
            self.lua.execute(b'client = {notify=function(...) end}; spots = {}; spots_version = 0')
            api = self.lua.execute((CORE + '\nlocal function read_file(path)' + IO +
                                    '\nreturn {save=save_spots, load=load_spots, set=function(v) spots=v end}').encode())
            api[b'set'](self.record())
            self.assertTrue(api[b'save']())
            first = path.read_bytes()
            api[b'set'](self.lua.table())
            self.assertTrue(api[b'save']())
            self.assertEqual(pathlib.Path(str(path) + '.bak').read_bytes(), first)
            path.write_bytes(b'broken')
            api[b'load']()
            api[b'set'](self.record())
            self.assertFalse(api[b'save']())
            self.assertEqual(path.read_bytes(), b'broken')

    def test_missing_primary_with_backup_blocks_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'spots.bin'
            backup = pathlib.Path(str(path) + '.bak')
            backup.write_bytes(b'backup')
            self.lua.globals()[b'spots_file'] = str(path).encode()
            self.lua.globals()[b'legacy_file'] = str(path.with_suffix('.txt')).encode()
            self.lua.execute(b'client = {notify=function(...) end}; spots = {}; spots_version = 0')
            api = self.lua.execute((CORE + '\nlocal function read_file(path)' + IO +
                                    '\nreturn {save=save_spots, load=load_spots}').encode())
            api[b'load']()
            self.assertFalse(api[b'save']())
            self.assertFalse(path.exists())
            self.assertEqual(backup.read_bytes(), b'backup')

    def test_missing_primary_with_temporary_file_blocks_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'spots.bin'
            pending = pathlib.Path(str(path) + '.tmp')
            pending.write_bytes(b'interrupted')
            self.lua.globals()[b'spots_file'] = str(path).encode()
            self.lua.globals()[b'legacy_file'] = str(path.with_suffix('.txt')).encode()
            self.lua.execute(b'client = {notify=function(...) end}; spots = {}; spots_version = 0')
            api = self.lua.execute((CORE + '\nlocal function read_file(path)' + IO +
                                    '\nreturn {save=save_spots, load=load_spots}').encode())
            api[b'load']()
            self.assertFalse(api[b'save']())
            self.assertEqual(pending.read_bytes(), b'interrupted')
            self.assertFalse(path.exists())

    def test_failed_install_restores_previous_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'spots.bin'
            self.lua.globals()[b'spots_file'] = str(path).encode()
            self.lua.globals()[b'legacy_file'] = str(path.with_suffix('.txt')).encode()
            self.lua.execute(b'client = {notify=function(...) end}; spots = {}; spots_version = 0')
            api = self.lua.execute((CORE + '\nlocal function read_file(path)' + IO +
                                    '\nreturn {save=save_spots, set=function(v) spots=v end}').encode())
            api[b'set'](self.record())
            self.assertTrue(api[b'save']())
            original = path.read_bytes()
            self.lua.execute(b"""local rename = os.rename
                os.rename = function(from, to)
                    if from == spots_file .. '.tmp' then return nil, 'simulated failure' end
                    return rename(from, to)
                end""")
            api[b'set'](self.lua.table())
            self.assertFalse(api[b'save']())
            self.assertEqual(path.read_bytes(), original)

    def test_missing_primary_during_session_preserves_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / 'spots.bin'
            self.lua.globals()[b'spots_file'] = str(path).encode()
            self.lua.globals()[b'legacy_file'] = str(path.with_suffix('.txt')).encode()
            self.lua.execute(b'client = {notify=function(...) end}; spots = {}; spots_version = 0')
            api = self.lua.execute((CORE + '\nlocal function read_file(path)' + IO +
                                    '\nreturn {save=save_spots, set=function(v) spots=v end}').encode())
            api[b'set'](self.record())
            self.assertTrue(api[b'save']())
            self.assertTrue(api[b'save']())
            backup = pathlib.Path(str(path) + '.bak')
            original = backup.read_bytes()
            path.unlink()
            self.assertFalse(api[b'save']())
            self.assertEqual(backup.read_bytes(), original)
            self.assertFalse(path.exists())

    def test_script_syntax(self):
        result = self.lua.eval(b'function(s) return loadstring(s) end')(SOURCE.encode())
        self.assertFalse(isinstance(result, tuple), result)


if __name__ == '__main__':
    unittest.main()
