"""Unit checks for selected game-independent behaviour with mocked Spectral APIs."""
import pathlib
import unittest

from lupa.luajit21 import LuaRuntime

SOURCE = (pathlib.Path(__file__).resolve().parents[1] / 'grenade_helper.lua').read_text()


class BehaviorTests(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True)

    def test_draft_survives_failed_save_without_duplicate(self):
        add = SOURCE.split('local function add_spot(s)', 1)[1].split('\nfunction save_here()', 1)[0]
        draft = SOURCE.split('function add_draft()', 1)[1].split('\nfunction dismiss_draft()', 1)[0]
        api = self.lua.execute('''
            local spots, spots_version = {}, 0
            local draft = {map="de_test", grenade="Smoke", throw=""}
            local success = false
            local new_name = { get=function() return "test" end, set=function() end }
            local engine = {get_level_name_short=function() return "de_test" end}
            local client = {notify=function() end}
            local function save_spots() return success end
            local function states_label() return "STAND" end
            local function move_label() return nil end
            local function add_spot(s) ''' + add + '''
            local function add_draft() ''' + draft + '''
            return {add=add_draft, count=function() return #spots end,
                draft=function() return draft end, enable=function() success=true end}
        ''')
        api['add']()
        self.assertEqual(api['count'](), 0)
        self.assertIsNotNone(api['draft']())
        api['enable']()
        api['add']()
        self.assertEqual(api['count'](), 1)
        self.assertIsNone(api['draft']())

    def test_height_is_required_for_arrival(self):
        walk = SOURCE.split('local POSITION_HEIGHT_TOLERANCE = 4', 1)[1].split('\nevents.create_move:set', 1)[0]
        run = self.lua.execute('''
            local mt = {}
            mt.__index = {length2d=function(v) return math.sqrt(v.x*v.x+v.y*v.y) end}
            mt.__add = function(a,b) return setmetatable({x=a.x+b.x,y=a.y+b.y,z=a.z+b.z},mt) end
            mt.__sub = function(a,b) return setmetatable({x=a.x-b.x,y=a.y-b.y,z=a.z-b.z},mt) end
            mt.__mul = function(a,b) return setmetatable({x=a.x*b,y=a.y*b,z=a.z*b},mt) end
            local function v(x,y,z) return setmetatable({x=x,y=y,z=z},mt) end
            local POSITION_HEIGHT_TOLERANCE = 4
        ''' + walk + '''
            return function(z)
                local cmd = {walk=function() end, get_viewangles=function() return {y=0} end}
                local me = {velocity=function() return v(0,0,0) end}
                return walk_toward(cmd, me, v(0,0,0), v(0,0,z))
            end
        ''')
        self.assertTrue(run(4))
        self.assertFalse(run(5))
        self.assertFalse(run(-100))

    def test_filtered_groups_cache_and_invalidation(self):
        groups = SOURCE.split('local GROUP_RADIUS = 8', 1)[1].split('\nlocal function position_name', 1)[0]
        run = self.lua.execute("""
            local GROUP_RADIUS = 8
            local spots_version = 0
            local mt = {__index={dist=function(a,b)
                return math.sqrt((a.x-b.x)^2 + (a.y-b.y)^2 + (a.z-b.z)^2)
            end}}
            local function pos(x) return setmetatable({x=x,y=0,z=0},mt) end
            local spots = {
                {map="map", grenade="Smoke", pos=pos(0)},
                {map="map", grenade="Flash", pos=pos(1)},
            }
        """ + groups + """
            return function()
                local g = get_groups("map")[1]
                local a = matching_spots(g, "Smoke", false)
                local same = a == matching_spots(g, "Smoke", false)
                local all = matching_spots(g, nil, true)
                local missing = matching_spots(g, nil, false)
                local initial = #a == 1 and #all == 2 and #missing == 0
                spots[2].grenade = "Smoke"
                spots_version = spots_version + 1
                local updated = matching_spots(get_groups("map")[1], "Smoke", false)
                return same and initial and #updated == 2 and updated ~= a
            end
        """)
        self.assertTrue(run())

    def test_text_width_cache_bounded_and_font_specific(self):
        code = SOURCE.split('local width_cache, width_cache_size = {}, 0', 1)[1].split('\n-- The ring shape', 1)[0]
        run = self.lua.execute("""
            local width_cache, width_cache_size = {}, 0
            local calls = 0
            local render = {measure_text=function(text, font)
                calls = calls + 1
                return {x=#text + font}
            end}
        """ + code + """
            return function()
                local a, b, c = text_width("hello", 1), text_width("hello", 1), text_width("hello", 2)
                local cached = a == 6 and b == 6 and c == 7 and calls == 2
                for i=1, 2100 do text_width(tostring(i), 1) end
                return cached and width_cache_size <= WIDTH_CACHE_LIMIT and text_width("hello", 1) == 6
            end
        """)
        self.assertTrue(run())

    def test_conflicting_settings(self):
        code = SOURCE.split('local function throw_conflict(states)', 1)[1].split('\nlocal function has_move', 1)[0]
        validate = self.lua.execute("""
            local bit = require("bit")
            local function throw_conflict(states)
        """ + code + """
            return function()
                return throw_conflict({Run=true, Walk=true}) ~= nil
                    and throw_conflict({["Left click"]=true, ["Both clicks"]=true}) ~= nil
                    and throw_conflict({Jump=true, ["Right click"]=true}) == nil
                    and keys_conflict(3) ~= nil and keys_conflict(12) ~= nil
                    and keys_conflict(5) == nil
            end
        """)
        self.assertTrue(validate())

    def test_recording_keeps_existing_draft(self):
        code = SOURCE.split('local function rec_finish(p)', 1)[1].split('\nfunction add_draft()', 1)[0]
        run = self.lua.execute("""
            local draft = {name="original"}
            local notices = 0
            local client = {notify=function() notices = notices + 1 end}
            local engine = {get_level_name_short=function() return "map" end}
            local function states_text() return "" end
            local function rec_finish(p)
        """ + code + """
            return function()
                rec_finish({states={}, spot={name="new"}})
                return draft.name == "original" and notices == 1
            end
        """)
        self.assertTrue(run())

    def test_nearest_uses_actual_position_and_aim_for_near_ties(self):
        code = SOURCE.split('local function nearest_lineup(me, map, origin, view, all)', 1)[1].split('\n-- one tick of walking', 1)[0]
        run = self.lua.execute("""
            local GROUP_RADIUS = 8
            local function pos(x) return {x=x, dist=function(a,b) return math.abs(a.x-b.x) end} end
            local groups = {
                {pos=pos(0), spots={{id="far",pos=pos(8),grenade="Smoke",angles=0}}},
                {pos=pos(10), spots={{id="near",pos=pos(2),grenade="Smoke",angles=30},
                                     {id="aimed",pos=pos(2.5),grenade="Smoke",angles=0}}}
            }
            local function get_groups() return groups end
            local function matching_spots(g) return g.spots end
            local function held_grenade() return "Smoke" end
            local function angle_delta(view, angle) return math.abs(view-angle) end
            local walk_distance = {get=function() return 20 end}
            local function nearest_lineup(me, map, origin, view, all)
        """ + code + """
            return function() return nearest_lineup(nil, "map", pos(0), 0, false).id end
        """)
        self.assertEqual(run(), 'aimed')

    def test_delete_requires_confirmation_and_rolls_back_failure(self):
        code = SOURCE.split('function delete_selected()', 1)[1].split('\n-- ---- exchange and undo', 1)[0]
        run = self.lua.execute("""
            local selected = {name="a"}
            local spots = {selected}
            local pending_delete, undo_record, spots_version, ok = nil, nil, 0, false
            local client = {notify=function() end}
            local function save_spots() return ok end
            local function delete_selected()
        """ + code + """
            return function()
                delete_selected()
                if #spots ~= 1 then return false end
                pending_delete = selected
                delete_selected()
                if #spots ~= 1 or not selected or pending_delete then return false end
                ok = true; pending_delete = selected
                delete_selected()
                return #spots == 0 and selected == nil and undo_record and undo_record.spot.name == "a"
            end
        """)
        self.assertTrue(run())

    def test_recording_ignores_click_release_after_grenade_change(self):
        section = SOURCE.split('-- ---- recording throws', 1)[1]
        callback = section.split('events.create_move:set(function(cmd)', 1)[1].split('\nevents.render:set', 1)[0]
        run = self.lua.execute("""
            local rec = {start_pos=nil, move_start=nil, clicks=nil, pending=nil, map=nil}
            local function reset_recording() rec.start_pos=nil; rec.move_start=nil; rec.clicks=nil; rec.pending=nil; rec.map=nil end
            local grenade, buttons = 'Smoke', {}
            local function held_grenade() return grenade end
            local function rec_finish() end
            local REC_BUTTONS = {{'forward',1},{'back',2},{'move_left',4},{'move_right',8}}
            local REC_JUMP_WINDOW = .25
            local run = nil
            local enabled={get=function() return true end}
            local record={get=function() return true end}
            local engine={is_in_game=function() return true end, get_level_name_short=function() return 'map' end}
            local me={alive=function() return true end, origin=function() return {} end}
            local entities={local_player=function() return me end}
            local globals={realtime=function() return 1 end}
            local cmd={has_button=function(_,name) return buttons[name] or false end,
                get_viewangles=function() return {x=1,y=2} end}
            local function vector(x,y,z) return {x=x,y=y,z=z} end
            local events={create_move={}}
            function events.create_move:set(fn) self.fn=fn end
            events.create_move:set(function(cmd)
        """ + callback + """
            return function()
                buttons.attack=true; events.create_move.fn(cmd)
                grenade='Flash'; buttons.attack=false; events.create_move.fn(cmd)
                if rec.pending ~= nil then return false end
                buttons.attack=true; events.create_move.fn(cmd)
                buttons.attack=false; events.create_move.fn(cmd)
                return rec.pending ~= nil and rec.pending.spot.grenade == 'Flash'
            end
        """)
        self.assertTrue(run())

    def test_pending_edits_flush_on_normal_unload(self):
        callbacks = SOURCE.split('events.render:set(function()\n    if save_at and globals.realtime() >= save_at', 1)[1].split('\nfunction delete_selected()', 1)[0]
        run = self.lua.execute("""
            local save_at, now, saves = 5, 0, 0
            local globals = {realtime=function() return now end}
            local function save_spots() saves=saves+1 end
            local events={render={}, unload={}}
            function events.render:set(fn) self.fn=fn end
            function events.unload:set(fn) self.fn=fn end
            events.render:set(function()
                if save_at and globals.realtime() >= save_at
        """ + callbacks + """
            return function()
                events.render.fn()
                if saves ~= 0 then return false end
                events.unload.fn()
                if saves ~= 1 or save_at ~= nil then return false end
                events.unload.fn()
                return saves == 1
            end
        """)
        self.assertTrue(run())

    def test_recording_reset_clears_all_state(self):
        code = SOURCE.split('local rec = {', 1)[1].split('\nlocal function rec_finish', 1)[0]
        run = self.lua.execute('local rec = {' + code + '''
            return function()
                rec.start_pos=1; rec.move_start=2; rec.clicks=3; rec.pending=4; rec.map="map"
                reset_recording()
                return rec.start_pos == nil and rec.move_start == nil and rec.clicks == nil
                    and rec.pending == nil and rec.map == nil
            end
        ''')
        self.assertTrue(run())


if __name__ == '__main__':
    unittest.main()
