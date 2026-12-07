"""Bezier aim tests with a simulated clock and view-angle command."""
import pathlib
import unittest

from lupa.luajit21 import LuaRuntime

SOURCE = (pathlib.Path(__file__).resolve().parents[1] / 'grenade_helper.lua').read_text()
AIM = SOURCE.split('local function bezier_progress(t)', 1)[1].split('\n-- Choose by actual lineup position', 1)[0]


class AimTests(unittest.TestCase):
    def setUp(self):
        lua = LuaRuntime(unpack_returned_tuples=True)
        self.api = lua.execute('''
            local clock, setting = 0, 50
            local globals = {realtime=function() return clock end}
            local smoothing = {get=function() return setting end}
            local function vector(x,y,z) return {x=x,y=y,z=z} end
            local function wrap_angle(a) return (a + 180) % 360 - 180 end
            local function angle_delta(a,b)
                local p, y = a.x-b.x, wrap_angle(a.y-b.y)
                return math.sqrt(p*p+y*y)
            end
            local function bezier_progress(t)
        ''' + AIM + '''
            local cmd = {angles=vector(0,0,0)}
            function cmd:get_viewangles() return self.angles end
            function cmd:set_viewangles(v) self.angles=v end
            local state
            return {
                progress=bezier_progress,
                reset=function(x,y,s) clock=0; setting=s; state=nil; cmd.angles=vector(x,y,0) end,
                step=function(now,x,y)
                    clock=now
                    local finished
                    state, finished=ease_aim(cmd,vector(x,y,0),state)
                    return cmd.angles.x,cmd.angles.y,finished
                end,
                manual=function(x,y) cmd.angles=vector(x,y,0) end,
                setting=function(s) setting=s end,
                duration=function() return state and state.duration end,
            }
        ''')

    def test_bezier_progress_and_tangents(self):
        f = self.api['progress']
        self.assertEqual(f(0), 0)
        self.assertEqual(f(1), 1)
        self.assertAlmostEqual(f(.5), .5)
        self.assertLess(f(.01), .001)
        self.assertLess(1 - f(.99), .001)
        values = [f(i / 100) for i in range(101)]
        self.assertEqual(values, sorted(values))

    def test_wrap_and_exact_end(self):
        self.api['reset'](0, 179, 50)
        self.api['step'](0, 20, -179)
        duration = self.api['duration']()
        pitch, yaw, finished = self.api['step'](duration / 2, 20, -179)
        self.assertAlmostEqual(pitch, 10)
        self.assertAlmostEqual(yaw, -180)
        self.assertFalse(finished)
        pitch, yaw, finished = self.api['step'](duration, 20, -179)
        self.assertTrue(finished)
        self.assertAlmostEqual(pitch, 20)
        self.assertAlmostEqual(yaw, -179)

    def test_independent_of_tick_intervals(self):
        def simulate(step):
            self.api['reset'](0, 0, 80)
            self.api['step'](0, 20, 100)
            duration = self.api['duration']()
            t = step
            while t < duration * .5:
                self.api['step'](t, 20, 100)
                t += step
            mid = self.api['step'](duration * .5, 20, 100)
            end = self.api['step'](duration + step, 20, 100)
            return mid, end
        for result in (simulate(1 / 64), simulate(1 / 128), simulate(.2)):
            self.assertAlmostEqual(result[0][0], 10)
            self.assertAlmostEqual(result[0][1], 50)
            self.assertEqual(result[1], (20, 100, True))

    def test_instant_retarget_and_manual_interruption(self):
        self.api['reset'](0, 0, 0)
        self.assertEqual(self.api['step'](0, 15, 180), (15, -180, True))
        self.api['reset'](0, 0, 50)
        self.api['step'](0, 0, 90)
        self.api['step'](.1, 0, 90)
        self.api['manual'](5, 20)
        self.assertEqual(self.api['step'](.2, 0, 90), (5, 20, False))
        self.assertEqual(self.api['step'](.3, 0, 45), (5, 20, False))
        self.api['setting'](0)
        self.assertEqual(self.api['step'](.4, 0, 45), (0, 45, True))


if __name__ == '__main__':
    unittest.main()
