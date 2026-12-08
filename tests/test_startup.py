"""Load the whole script under LuaJIT with a minimal host stub."""
import pathlib
import unittest

from lupa.luajit21 import LuaRuntime

ROOT = pathlib.Path(__file__).resolve().parents[1]


class StartupTests(unittest.TestCase):
    def test_startup_and_idle_callbacks_with_shipped_database(self):
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute('''
            bit = require('bit')
            function vector(x,y,z) return {x=x or 0,y=y or 0,z=z or 0} end
            function color(...) return {} end
            local function control(value)
                local c = {value=value}
                function c:tooltip() return self end
                function c:visible() return self end
                function c:get() return self.value end
                function c:set(v) self.value=v end
                function c:on_change(fn) self.callback=fn end
                return c
            end
            ui = {is_open=function() return false end}
            function ui.group()
                return {
                    switch=function(_,_,v) return control(v) end,
                    combo=function(_,_,_,v) return control(v) end,
                    multi_combo=function(_,_,_,v) return control(v) end,
                    slider_int=function(_,_,_,_,v) return control(v) end,
                    slider_float=function(_,_,_,_,v) return control(v) end,
                    input=function(_,_,v) return control(v) end,
                    color=function() return control({}) end,
                    hotkey=function() return control(false) end,
                    text=function() return control() end,
                    button=function() return control() end,
                }
            end
            local function event()
                local e = {callbacks={}}
                function e:set(fn) self.callbacks[#self.callbacks+1]=fn end
                return e
            end
            events = {render=event(), create_move=event(), unload=event()}
            render = {font=function() return 'font' end}
            engine = {is_in_game=function() return false end}
            entities = {local_player=function() return nil end}
            globals = {realtime=function() return 0 end}
            client = {notify=function() end}
        ''')
        source = (ROOT / 'grenade_helper.lua').read_text()
        source = source.replace('C:/spectral/scripts/grenade_spots.bin', (ROOT / 'grenade_spots.bin').as_posix())
        source = source.replace('C:/spectral/scripts/grenade_spots.txt', (ROOT / 'nonexistent-legacy.txt').as_posix())
        lua.execute(source)
        counts = lua.execute('''
            for _, fn in ipairs(events.render.callbacks) do fn() end
            local cmd = {get_viewangles=function() return vector() end}
            for _, fn in ipairs(events.create_move.callbacks) do fn(cmd) end
            return #events.render.callbacks, #events.create_move.callbacks
        ''')
        self.assertGreater(counts[0], 0)
        self.assertGreater(counts[1], 0)


if __name__ == '__main__':
    unittest.main()
