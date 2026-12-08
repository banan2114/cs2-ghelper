"""Library persistence tests with temporary files and a mocked save function."""
import pathlib
import tempfile
import unittest

from lupa.luajit21 import LuaRuntime

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'grenade_helper.lua').read_text()
BLOCK = SOURCE.split('-- ---- search, exchange and undo', 1)[1].split('    local library = ui.group', 1)[0]
BLOCK = BLOCK.replace('local exchange_path = "C:/spectral/scripts/grenade_lineups_export.txt"', 'local exchange_path = TEST_PATH')


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = pathlib.Path(self.temp.name) / 'exchange.txt'
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        self.lua.globals().TEST_PATH = str(self.path)
        self.api = self.lua.execute('''
            local spots, spots_version, undo_record, selected = {}, 0, nil, nil
            local ok, message = true, nil
            local client = {notify=function(_,text) message=text end}
            local bit = require('bit')
            local grenade_names = {"Smoke", "Flash", "HE", "Molotov", "Decoy"}
            local state_lookup = {}
            for _, n in ipairs({"Jump", "Crouch", "Run", "Walk", "Left click", "Right click", "Both clicks"}) do
                state_lookup[n:lower()] = n
            end
            local function vector(x,y,z) return {x=x,y=y,z=z} end
            local function parse_states(text)
                local result={}
                for token in text:gmatch("[^+,]+") do
                    local name=state_lookup[token:match("^%s*(.-)%s*$"):lower()]
                    if name then result[name]=true end
                end
                return result
            end
            local function throw_conflict(s)
                if s.Run and s.Walk then return 'conflict' end
            end
            local function keys_conflict(mask)
                if bit.band(mask,3)==3 or bit.band(mask,12)==12 then return 'conflict' end
            end
            local function save_spots() return ok end
        ''' + BLOCK + '''
            return {
                record=function(name)
                    return {map='de_test', grenade='Smoke', throw='Jump', name=name, position='',
                        keys=0, move_time=0, pos=vector(1,2,3), angles=vector(4,5,0)}
                end,
                set_selected=function(s) selected=s end,
                export=export_selected, import=import_lineups, undo=undo_delete,
                set_undo=function(s,i) undo_record={spot=s,index=i} end,
                count=function() return #spots end, spot=function(i) return spots[i] end,
                can_undo=function() return undo_record ~= nil end,
                fail_save=function() ok=false end, succeed_save=function() ok=true end,
                notice=function() return message end,
            }
        end
        ''')

    def test_export_import_deduplicate_and_preserve_previous_export(self):
        first = self.api['record']('first')
        self.api['set_selected'](first)
        self.api['export']()
        old = self.path.read_bytes()
        self.api['import']()
        self.assertEqual(self.api['count'](), 1)
        self.api['import']()
        self.assertEqual(self.api['count'](), 1)
        self.assertIn('No new lineups', self.api['notice']())
        second = self.api['record']('second')
        self.api['set_selected'](second)
        self.api['export']()
        self.assertEqual(pathlib.Path(str(self.path) + '.bak').read_bytes(), old)
        self.api['import']()
        self.assertEqual(self.api['count'](), 2)

    def test_import_failure_rolls_back_and_undo_is_retryable(self):
        first = self.api['record']('first')
        self.api['set_selected'](first)
        self.api['export']()
        self.api['fail_save']()
        self.api['import']()
        self.assertEqual(self.api['count'](), 0)
        self.api['set_undo'](first, 1)
        self.api['undo']()
        self.assertEqual(self.api['count'](), 0)
        self.assertTrue(self.api['can_undo']())
        self.api['succeed_save']()
        self.api['undo']()
        self.assertEqual(self.api['count'](), 1)
        self.assertFalse(self.api['can_undo']())
        self.api['set_undo'](first, 1)
        self.api['undo']()
        self.assertEqual(self.api['count'](), 1)
        self.assertIn('already exists', self.api['notice']())


class SearchTests(unittest.TestCase):
    def test_search_map_filter_pagination_and_selection(self):
        lua = LuaRuntime(unpack_returned_tuples=True)
        code = SOURCE.split('    local results, page, rows, last_refresh = {}, 1, {}, nil', 1)[1].split(
            '    library:button("Export selected",', 1)[0]
        api = lua.execute('''
            local spots, selected, pending_delete = {}, nil, nil
            local function spot(name, grenade, map) return {name=name, grenade=grenade, map=map, position='A'} end
            for i=1, 8 do spots[#spots+1]=spot('Smoke ' .. i,'Smoke','de_a') end
            spots[#spots+1]=spot('Flash B','Flash','de_a')
            spots[#spots+1]=spot('Smoke other','Smoke','de_b')
            local engine = {is_in_game=function() return true end, get_level_name_short=function() return 'de_a' end}
            local function exchange_line(s) return s.name end
            local function load_edit_fields() end
            local function control(v)
                local c={v=v}
                function c:get() return self.v end
                function c:set(x) self.v=x end
                function c:visible(fn) self.show=fn; return self end
                function c:on_change(fn) self.callback=fn end
                return c
            end
            local query, grenade_filter = control(''), control('All')
            local buttons={}
            local library={
                input=function(_,name) return control('') end,
                button=function(_,name,fn) local c=control(); c.click=fn; buttons[name]=c; return c end,
            }
            local results, page, rows, last_refresh = {}, 1, {}, nil
        ''' + code + '''
            return {
                refresh=refresh, query=function(v) query:set(v); query.callback() end,
                grenade=function(v) grenade_filter:set(v); grenade_filter.callback() end,
                count=function() return #results end, page=function() return page end,
                row=function(i) return rows[i]:get() end,
                click=function(name) buttons[name].click() end,
                selection=function() return selected and selected.name end,
            }
        ''')
        api['refresh']()
        self.assertEqual(api['count'](), 9)
        api['click']('Next results')
        self.assertEqual(api['page'](), 2)
        api['grenade']('Flash')
        self.assertEqual(api['page'](), 1)
        self.assertEqual(api['count'](), 1)
        self.assertIn('Flash B', api['row'](1))
        api['click']('Select result 1')
        self.assertEqual(api['selection'](), 'Flash B')
        api['grenade']('All')
        api['query']('SMOKE 4')
        self.assertEqual(api['count'](), 1)
        self.assertIn('Smoke 4', api['row'](1))


if __name__ == '__main__':
    unittest.main()
