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
            local clock, setting, humanized, curve = 0, 50, true, 60
            local curve_strength = {get=function() return curve end}
            local humanizer = {get=function() return humanized end}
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
                reset=function(x,y,s) clock=0; setting=s; humanized=true; curve=60; state=nil; cmd.angles=vector(x,y,0) end,
                step=function(now,x,y)
                    clock=now
                    local finished, interrupted
                    state, finished, interrupted=ease_aim(cmd,vector(x,y,0),state)
                    return cmd.angles.x,cmd.angles.y,finished, interrupted or false
                end,
                manual=function(x,y) cmd.angles=vector(x,y,0) end,
                setting=function(s) setting=s end,
                humanizer=function(v) humanized=v end,
                curve=function(v) curve=v end,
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
        for i in range(1, 21):
            pitch, yaw, finished, interrupted = self.api['step'](duration * i / 40, 20, -179)
        self.assertLess(abs(pitch - 10), 3)
        self.assertLess(abs(abs(yaw) - 180), 3)
        self.assertFalse(finished)
        for i in range(21, 41):
            pitch, yaw, finished, interrupted = self.api['step'](duration * i / 40, 20, -179)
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
            t = duration * .5 + step
            while t < duration:
                self.api['step'](t, 20, 100)
                t += step
            end = self.api['step'](duration + 1e-8, 20, 100)
            return mid, end
        results = [simulate(1 / 64), simulate(1 / 128), simulate(1 / 30)]
        for result in results:
            self.assertAlmostEqual(result[0][0], results[0][0][0])
            self.assertAlmostEqual(result[0][1], results[0][0][1])
            self.assertEqual(result[1], (20, 100, True, False))

    def test_instant_retarget_and_manual_interruption(self):
        self.api['reset'](0, 0, 0)
        self.assertEqual(self.api['step'](0, 15, 180), (15, -180, True, False))
        self.api['reset'](0, 0, 50)
        self.api['step'](0, 0, 90)
        self.api['step'](.1, 0, 90)
        self.api['manual'](5, 20)
        pitch, yaw, finished, interrupted = self.api['step'](.2, 0, 90)
        self.assertFalse(finished)
        self.assertTrue(interrupted)
        self.assertEqual((pitch, yaw), (5, 20))
        self.assertAlmostEqual(self.api['step'](.3, 0, 45)[1], yaw)
        self.api['setting'](0)
        self.assertEqual(self.api['step'](.4, 0, 45), (0, 45, True, False))


    def test_lagging_input_does_not_restart_aim(self):
        self.api['reset'](0, 0, 40)
        self.api['step'](0, 0, 170)
        duration = self.api['duration']()
        previous, last = 0, 0
        previous_pitch, last_pitch = 0, 0
        for i in range(1, 401):
            # Simulate an input command whose view is delayed by two ticks.
            self.api['manual'](previous_pitch, previous)
            pitch, yaw, finished, interrupted = self.api['step'](i / 128, 0, 170)
            self.assertFalse(interrupted)
            unwrapped = yaw if yaw >= 0 else yaw + 360
            self.assertGreaterEqual(unwrapped + 1e-8, last)
            self.assertLessEqual(unwrapped - last, 240 / 128 + 1e-6)
            previous, last = last, unwrapped
            previous_pitch, last_pitch = last_pitch, pitch
            if finished:
                break
        self.assertTrue(finished)
        self.assertAlmostEqual(last, 170)
        self.assertAlmostEqual(self.api['duration'](), duration)

    def test_unmodified_input_snapshot_does_not_count_as_manual_motion(self):
        self.api['reset'](0, 0, 40)
        self.api['step'](0, 0, 170)
        for i in range(1, 401):
            self.api['manual'](0, 0)
            pitch, yaw, finished, interrupted = self.api['step'](i / 128, 0, 170)
            self.assertFalse(interrupted)
            if finished:
                break
        self.assertTrue(finished)
        self.assertAlmostEqual(yaw, 170)

    def test_humanizer_toggle_and_curved_path(self):
        self.api['reset'](0, 0, 50)
        self.api['step'](0, 0, 90)
        duration = self.api['duration']()
        for i in range(1, 41):
            pitch, yaw, finished, interrupted = self.api['step'](duration * i / 80, 0, 90)
        self.assertGreater(abs(pitch), 3)
        self.assertAlmostEqual(yaw, 45)
        self.assertFalse(finished)
        self.api['humanizer'](False)
        self.assertEqual(self.api['step'](duration / 2 + 0.01, 0, 90), (0, 90, True, False))
        self.api['humanizer'](True)
        self.assertEqual(self.api['step'](duration / 2 + 0.02, 0, 120), (0, 90, False, False))

    def test_curve_strength_zero_and_manual_view_override(self):
        self.api['reset'](0, 0, 50)
        self.api['curve'](0)
        self.api['step'](0, 0, 90)
        duration = self.api['duration']()
        for i in range(1, 41):
            pitch, yaw, finished, interrupted = self.api['step'](duration * i / 80, 0, 90)
        self.assertAlmostEqual(pitch, 0)
        self.assertAlmostEqual(yaw, 45)
        self.assertFalse(interrupted)
        self.api['manual'](-10, yaw + 10)
        x, y, finished, interrupted = self.api['step'](duration / 2 + .01, 0, 90)
        self.assertEqual((x, y), (-10, yaw + 10))
        self.assertTrue(interrupted)
        self.assertFalse(finished)

    def test_near_vertical_limit_and_same_target(self):
        self.api['reset'](88.95, 0, 50)
        self.api['step'](0, 88.99, 90)
        duration = self.api['duration']()
        for i in range(1, 101):
            pitch, yaw, finished, interrupted = self.api['step'](duration * i / 100, 88.99, 90)
            self.assertLessEqual(abs(pitch), 89)
        self.assertTrue(finished)
        self.api['reset'](20, 10, 50)
        self.api['step'](0, 20, 10)
        duration = self.api['duration']()
        for i in range(1, 21):
            pitch, yaw, finished, interrupted = self.api['step'](duration * i / 20, 20, 10)
        self.assertTrue(finished)
        self.assertEqual((pitch, yaw), (20, 10))

    def test_long_hitch_does_not_skip_to_end(self):
        self.api['reset'](0, 0, 50)
        self.api['step'](0, 0, 90)
        _, yaw, finished, interrupted = self.api['step'](5, 0, 90)
        self.assertFalse(finished)
        self.assertLess(yaw, 1)


if __name__ == '__main__':
    unittest.main()
