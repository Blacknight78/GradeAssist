import gc
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from panel import Panel, tk
from survey import Survey,HOME
from terrain_view import LEFT,RIGHT,sample,snapshot


class ProfileTests(unittest.TestCase):
    def setUp(self):
        gc.collect()
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        settings=Path(self.enterContext(tempfile.TemporaryDirectory()))/"display.json"
        with patch("terrain_view.TerrainView.restore",return_value=False),patch("panel.DEFAULT_TEXT_SIZE",100),patch("panel.DISPLAY_SETTINGS",settings):
            self.p=p=Panel(root)
        self.v=p.terrain
        self.addCleanup(self.v.worker.shutdown)
        p.preview=Survey()
        self.s=p.preview
        p.select(None)
        self.v.switch()

    def event(self,key,tick=1):
        self.s.feed(f"tick {tick} stick {key} height mode at ({key}.00, 0.00), mark 1.000 m, area 0")
        self.v.sync()

    def test_picking(self):
        v=self.v
        self.event(1)
        self.event(4)
        self.assertEqual(v.pair,[1,4])
        self.assertIn("save",v.message)
        self.event(1,3)
        self.assertEqual(v.pair,[4,1])
        v.clear()
        self.event(2,4)
        self.assertEqual(v.pair,[2,None])
        self.event(4,5)
        self.assertEqual(v.pair,[2,4])
        v.swap()
        self.assertEqual(v.pair,[4,2])
        self.s.feed("tick 6 stick 2 pulled at (2.00, 0.00), mark 1.000 m, area 0")
        v.sync()
        self.assertEqual(v.pair,[4,None])
        self.p.group(1)
        self.assertEqual(v.pair,[None,None])

    def test_save_refresh_and_gaps(self):
        with tempfile.TemporaryDirectory() as d,patch("terrain_view.sample",return_value=[(0,1),(.25,None),(1,3)]) as scan:
            path=Path(d)/"test.save"
            path.write_bytes(b'a')
            self.s.save_path=path
            v=self.v
            self.event(1)
            self.event(2)
            v.job.result()
            v.poll()
            v.inspect(x=144)
            labels=[self.p.c.itemcget(i,"text") for i in self.p.c.find_all() if self.p.c.type(i)=="text"]
            self.assertIn("No ground data",labels)
            self.s.feed("tick 3 stick 2 at (2.00, 0.00), mark 1.020 m, +1 steps, area 0")
            v.sync()
            self.assertEqual(scan.call_count,1)
            path.write_bytes(b'changed')
            v.refresh()
            v.job.result()
            v.poll()
            self.assertEqual(scan.call_count,2)

    def test_dozer_marker_moves_without_a_saved_profile(self):
        self.p.preview=None
        self.p.watch.survey=self.s
        self.p.watch.closed=False
        self.s.site="Grade Assist Dozer Slope Test"
        self.event(1)
        self.event(5)
        v,c=self.v,self.p.c
        prefix="mod gradeassist_cat_d8: print: Grade Assist D8 | Live ground"

        def place(sample,x,z,ground):
            self.s.feed(f"{prefix}: {ground} m | Sample {sample} | X {x} m | Z {z} m")
            self.p.draw()
            marker,=c.find_withtag("dozer")
            return c.coords(marker)[0]

        def labels():
            return [c.itemcget(i,"text") for i in c.find_all() if c.type(i)=="text"]

        self.assertAlmostEqual(place(1,2,-3,6),LEFT+(RIGHT-LEFT)/4)
        self.assertIn("D8 ground 6.00 m  •  1.0 m from A  •  3.0 m off line",labels())
        self.assertAlmostEqual(place(2,7,-2,8),RIGHT)
        self.assertIn("D8 ground 8.00 m  •  2.0 m past B  •  2.0 m off line",labels())
        v.swap()
        marker,=c.find_withtag("dozer")
        self.assertEqual(c.coords(marker)[0],LEFT)
        self.assertIn("D8 ground 8.00 m  •  2.0 m before A  •  2.0 m off line",labels())
        self.assertTrue(all(c.bbox(i)[2]<=408 for i in c.find_all() if c.type(i)=="text"))
        self.s.feed(f"{prefix} unavailable | Sample 3")
        self.p.draw()
        self.assertFalse(c.find_withtag("dozer"))

    def test_valley(self):
        path=next(HOME.glob("*/saves/valley.save"),None)
        if not path:
            self.skipTest("Valley unavailable")
        self.s.load(path)
        v=self.v
        v.sync()
        if not {68,69}<=self.p.points.keys():
            self.skipTest("Original survey pair unavailable")
        for i,k in enumerate([68,69]):
            v.choose(i)
            v.pick(k)
        v.job.result(timeout=10)
        v.poll()
        self.assertEqual(len(v.data),102)
        self.assertTrue(all(h is not None for d,h in v.data))
        v.inspect(x=388)
        self.assertEqual(v.index,101)
        self.assertAlmostEqual(v.data[-1][0],25.217,places=3)
        self.assertEqual(v.pair,[68,69])
        self.assertFalse(any(self.p.c.bbox(i)[2]>408 for i in self.p.c.find_all() if self.p.c.type(i)=="text"))
