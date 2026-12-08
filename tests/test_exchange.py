"""Lineup interchange tests under LuaJIT."""
import pathlib
import unittest

from lupa.luajit21 import LuaRuntime

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'grenade_helper.lua').read_text()
CORE = SOURCE.split('-- >>> exchange core', 1)[1].split('-- <<< exchange core', 1)[0]


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True, encoding=None)
        prefix = b'''
            local EXCHANGE_HEADER, EXCHANGE_LIMIT, EXCHANGE_MAX_ROWS = "GH-LINEUPS-1", 1024*1024, 1000
            local grenade_names = {"Smoke", "Flash", "HE", "Molotov", "Decoy"}
            local state_lookup = {}
            for _, n in ipairs({"Jump", "Crouch", "Run", "Walk", "Left click", "Right click", "Both clicks"}) do
                state_lookup[n:lower()] = n
            end
            local function vector(x,y,z) return {x=x,y=y,z=z} end
            local function parse_states(text)
                local result = {}
                for token in text:gmatch("[^+,]+") do
                    local name = state_lookup[token:match("^%s*(.-)%s*$"):lower()]
                    if name then result[name] = true end
                end
                return result
            end
            local function throw_conflict(s)
                if s.Run and s.Walk then return 'conflict' end
                if (s['Left click'] and 1 or 0) + (s['Right click'] and 1 or 0) + (s['Both clicks'] and 1 or 0) > 1 then return 'conflict' end
            end
            local function keys_conflict(mask)
                local bit=require('bit')
                if bit.band(mask,3)==3 or bit.band(mask,12)==12 then return 'conflict' end
            end
        '''
        self.api = self.lua.execute(prefix + CORE.encode() + b'\nreturn {line=exchange_line, parse=parse_exchange}')
        # vector is scoped inside the compiled core, so construct the table in Python.
        self.record = self.lua.table_from({
            b'map': b'de_test', b'grenade': b'Smoke', b'throw': b'Jump + Run',
            b'name': 'test|%\nТест'.encode(), b'position': b'A', b'keys': 5, b'move_time': 1.25,
            b'pos': self.lua.table_from({b'x': -123.45, b'y': 1, b'z': 2}),
            b'angles': self.lua.table_from({b'x': -10.125, b'y': 179.999, b'z': 0}),
        })

    def test_round_trip_escaped_and_utf8(self):
        line = self.api[b'line'](self.record)
        self.assertIn(b'%7C%25%0A', line)
        decoded = self.api[b'parse'](b'GH-LINEUPS-1\n' + line + b'\n')
        self.assertEqual(decoded[1][b'name'], self.record[b'name'])
        self.assertEqual(decoded[1][b'keys'], 5)
        self.assertEqual(self.api[b'line'](decoded[1]), line)

    def test_invalid_files_rejected(self):
        line = self.api[b'line'](self.record)
        examples = [b'', b'OTHER\n' + line, b'GH-LINEUPS-1\n' + line.replace(b'%7C', b'%QZ'),
                    b'GH-LINEUPS-1\n' + line.replace(b'Smoke', b'Unknown'),
                    b'GH-LINEUPS-1\n' + line.replace(b'|5|1.250|', b'|3|1.250|'),
                    b'GH-LINEUPS-1\n' + line.replace(b'|-123.45|', b'|nan|'),
                    b'GH-LINEUPS-1\n' + line + b'|extra', b'GH-LINEUPS-1\n']
        for data in examples:
            with self.subTest(data=data):
                result, reason = self.api[b'parse'](data)
                self.assertIsNone(result)
                self.assertTrue(reason)

    def test_shipped_database_round_trip(self):
        lua = LuaRuntime(unpack_returned_tuples=True, encoding=None)
        state_code = SOURCE.split('local state_lookup = {}', 1)[1].split('\nlocal function has_move', 1)[0]
        storage = SOURCE.split('-- >>> storage core', 1)[1].split('-- <<< storage core', 1)[0]
        lua.execute(b'function vector(x,y,z) return {x=x,y=y,z=z} end; bit=require("bit")')
        api = lua.execute(b"""
            local EXCHANGE_HEADER, EXCHANGE_LIMIT, EXCHANGE_MAX_ROWS = "GH-LINEUPS-1", 1024*1024, 1000
            local state_names = {"Jump", "Crouch", "Run", "Walk", "Left click", "Right click", "Both clicks"}
            local key_names = {"Forward", "Back", "Left", "Right"}
            local grenade_names = {"Smoke", "Flash", "HE", "Molotov", "Decoy"}
            local state_lookup = {}
        """ + state_code.encode() + storage.encode() + CORE.encode() + b"""
            return function(data)
                local source, err = decode_spots(data)
                if not source then return false, err end
                local lines={EXCHANGE_HEADER}
                for _, spot in ipairs(source) do lines[#lines+1]=exchange_line(spot) end
                local imported, error_message=parse_exchange(table.concat(lines,'\\n') .. '\\n')
                if not imported then return false, error_message end
                if #source ~= #imported then return false, 'count mismatch' end
                for i, spot in ipairs(source) do
                    if exchange_line(spot) ~= exchange_line(imported[i]) then return false, 'record mismatch' end
                end
                return true, #imported
            end
        """)
        ok, count = api((ROOT / 'grenade_spots.bin').read_bytes())
        self.assertTrue(ok, count)
        self.assertGreater(count, 0)

    def test_multiple_rows_crlf_and_limit(self):
        line = self.api[b'line'](self.record)
        result = self.api[b'parse'](b'GH-LINEUPS-1\r\n' + line + b'\r\n' + line + b'\r\n')
        self.assertEqual(len(result), 2)
        result, reason = self.api[b'parse'](b'GH-LINEUPS-1\n' + (line + b'\n') * 1001)
        self.assertIsNone(result)
        self.assertEqual(reason, b'too many lineups')


if __name__ == '__main__':
    unittest.main()
