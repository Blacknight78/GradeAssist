import tempfile
import unittest
from unittest.mock import patch
from survey import Survey, Watch, Path, measure, HOME, EVENT


class Tests(unittest.TestCase):
    def test_run(self):
        self.assertEqual(measure((0,0,0),(3,4,.5)),(5,.5,10))
        self.assertIsNone(measure((0,0,0),(0,0,1))[2])

    def test_events(self):
        s=Survey()
        for i in [1,2,3]:
            self.assertTrue(s.feed(f"tick 0 stick {i} planted at ({i}.00, 0.00), mark 1.000 m, area 0"))
        s.feed("tick 1 stick 2 at (2.00, 0.00), mark 1.500 m, +25 steps, area 0")
        self.assertEqual([r[-1] for r in s.rows()],[50,-50])
        s.feed("tick 2 stick 2 pulled at (2.00, 0.00), mark 1.500 m, area 0")
        self.assertEqual(s.rows(),[(1,3,2,0,0)])
        s.feed("tick 3 sticks in hand: area 1")
        self.assertFalse(s.rows())
        s.feed("tick 4 sticks read as pad, area 0")
        self.assertEqual(s.groups[0][0],"Pad")
        s.feed("tick 5 2 stick(s) cleared, area 0")
        self.assertFalse(s.rows())

    def test_grade_stick_tool_follows_game_belt(self):
        state=Survey()
        state.feed("site 'Flower Hill' loaded in 12 ms")
        self.assertTrue(state.feed("tick 1117995 belt sticks"))
        self.assertTrue(state.grade_stick_in_hand)
        self.assertTrue(state.feed("tick 1118263 belt none"))
        self.assertFalse(state.grade_stick_in_hand)
        state.feed("tick 1118300 belt sticks")
        state.feed("site 'Another test site' loaded in 12 ms")
        self.assertFalse(state.grade_stick_in_hand)

    def test_tail(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/"log"
            w=Watch(p)
            p.write_bytes(b"tick 0 stick 1 planted at (1.00, 2.00), mark 2.100 m, area 0")
            w.poll()
            self.assertIsNone(w.survey.focus)
            with p.open("ab") as f:
                f.write(b"\r\n")
            self.assertTrue(w.poll())
            self.assertEqual(w.survey.focus,1)
            self.assertFalse(w.poll())
            p.write_bytes(b"new\n")
            self.assertTrue(w.poll())
            self.assertIsNone(w.survey.focus)

    def test_real_log(self):
        path=next(HOME.glob("*/log/run.20261213-171230*"),None)
        if not path:
            self.skipTest("Local replay unavailable")
        s=Survey()
        for line in path.read_text(errors="ignore").splitlines():
            if EVENT.match(line) or line.startswith("tick ") and "stick" in line:
                s.feed(line)
        self.assertAlmostEqual(s.rows()[-1][-1],13.77,places=2)
        self.assertAlmostEqual(s.groups[1][1][2][2],-40)

    def test_loaded_mod_version_follows_current_log(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"log"
            path.write_text(
                "mod: loaded 'gradeassist_crawler' 8 from workshop-mods/1234567890\n"
                "mod: refused 'gradeassist_crawler' 6 from mods/gradeassist_crawler\n"
                "site 'Flower Hill' loaded in 12 ms\n"
            )
            watch=Watch(path)
            self.assertTrue(watch.poll())
            self.assertEqual(watch.mod_versions,{"gradeassist_crawler":8})
            path.write_text("site 'start' loaded in 12 ms\n")
            self.assertTrue(watch.poll())
            self.assertEqual(watch.mod_versions,{})

    def test_only_recent_live_dozer_readings_are_used(self):
        prefix="mod gradeassist_cat_d8: print: Grade Assist D8 | Live ground"
        reading=f"{prefix}: 34.00 m | Sample 691 | X 57.47 m | Z 95.77 m\n"
        unavailable=f"{prefix} unavailable | Sample 692\n"
        with tempfile.TemporaryDirectory() as folder, patch("survey.time.monotonic") as clock:
            path=Path(folder)/"log"
            path.write_text("site 'Grade Assist Dozer Slope Test' loaded in 1 ms\n"+reading)
            watch=Watch(path)
            clock.return_value=100
            watch.poll()
            self.assertIsNone(watch.survey.dozer)

            def append(line):
                with path.open("a") as log:
                    log.write(line)
                return watch.poll()

            self.assertTrue(append(reading))
            self.assertEqual(watch.survey.dozer,(57.47,95.77,34.00))
            clock.return_value=109
            self.assertFalse(append(reading))
            clock.return_value=112
            self.assertFalse(watch.poll())
            self.assertTrue(append(unavailable))
            self.assertIsNone(watch.survey.dozer)

            self.assertTrue(append(reading))
            clock.return_value=123
            self.assertTrue(watch.poll())
            self.assertIsNone(watch.survey.dozer)
            self.assertTrue(append(reading))
            self.assertTrue(append("site 'Another test site' loaded in 1 ms\n"))
            self.assertIsNone(watch.survey.dozer)
            self.assertTrue(append(reading+"exit: code 0\n"))
            self.assertIsNone(watch.survey.dozer)

    def test_completed_capture_belongs_to_current_site(self):
        state=Survey()
        folder=HOME/"123"/"dumps"/"mark_123_t100"
        capture=folder.with_suffix(".zip")
        state.feed("site 'Valley' loaded in 12 ms")
        state.feed(f"mark tick 100 -> {folder}")
        self.assertIsNone(state.capture_path)
        self.assertFalse(state.feed(f"toast: debug dump done in 1.1 s -> {capture.name}"))
        self.assertTrue(state.feed(f"debug dump done in 1.1 s -> {capture}"))
        self.assertEqual(state.capture_path,capture)
        state.feed(f"mark tick 100 -> {folder}")
        state.feed("site 'Other site' loaded in 12 ms")
        self.assertFalse(state.feed(f"debug dump done in 1.1 s -> {capture}"))
        self.assertIsNone(state.capture_path)

    def test_vehicle_protocol_tracks_instances_and_prefers_occupied(self):
        state=Survey()
        state.feed("site 'Test slope' loaded in 1 ms")
        ground="Ground 30.00 m | X -68.36 m | Z 14.09 m"

        def feed(mod,instance,occupied,position=ground):
            return state.feed(f"mod {mod}: print: Grade Assist v1 | Instance {instance} | Occupied {occupied} | {position}")

        with patch("survey.time.monotonic",return_value=100) as clock:
            self.assertTrue(feed("example_dozer","first",0))
            self.assertFalse(feed("example_dozer","second",0))
            self.assertTrue(feed("example_dozer","second",1))
            self.assertEqual(state.tracked_vehicle,(("example_dozer","second"),(-68.36,14.09,30)))
            self.assertFalse(feed("example_tractor","second",0))
            self.assertEqual(len(state.vehicles),3)
            self.assertTrue(feed("example_dozer","second",0,"Ground unavailable"))
            self.assertNotIn(("example_dozer","second"),state.vehicles)
            clock.return_value=107
            feed("example_tractor","second",1)
            clock.return_value=111
            state.expire_vehicles()
            self.assertEqual(list(state.vehicles),[("example_tractor","second")])
            self.assertFalse(feed("example_dozer","bad id",1))
            state.feed("site 'Another slope' loaded in 1 ms")
            self.assertEqual(state.tracked_vehicle,(None,None))


if __name__=="__main__":
    unittest.main()
