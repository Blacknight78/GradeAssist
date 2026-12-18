import gc
import os
import struct
import tempfile
import time
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from panel import Panel, tk
from earthwork import Earthwork, accumulate, road_earthwork
from live_profile import LiveEarthwork
from pad import build_pad
from survey import Survey,HOME
from terrain_view import LEFT,RIGHT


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
        reading=[(0,1),(.25,None),(1,3)],Earthwork(1,2,6,4,2)
        with tempfile.TemporaryDirectory() as d,patch("terrain_view.sample",return_value=reading) as scan:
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
            v.job.result()
            v.poll()
            self.assertEqual(scan.call_count,2)
            path.write_bytes(b'changed')
            v.refresh()
            v.job.result()
            v.poll()
            self.assertEqual(scan.call_count,3)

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

    def test_road_player_follows_connected_pairs_in_both_directions(self):
        panel,view,state=self.p,self.v,self.s
        panel.preview=None
        panel.watch.survey=state
        panel.watch.closed=False
        state.feed("site 'Road test' loaded in 1 ms")
        state.feed("tick 1 belt sticks")
        panel.points.update({1:(0,0,2),2:(10,0,3),3:(10,10,5),4:(20,10,6)})
        view.sync()
        view.pair=[1,2]
        view.refresh()

        def place(point):
            with patch("terrain_view.read_player_position",return_value=point):
                view.poll()
            return panel.c.find_withtag("road_player")

        self.assertTrue(place((9.9,.2)))
        self.assertEqual(view.pair,[1,2])
        place((10,2))
        self.assertEqual(view.pair,[2,3])
        self.assertTrue(place((10,-4)))
        self.assertEqual(view.pair,[2,3])
        place((8,0))
        self.assertEqual(view.pair,[1,2])
        view.swap()
        place((10,3))
        self.assertEqual(view.pair,[3,2])
        panel.disabled.add((False,state.site,state.area,4))
        place((14,10))
        self.assertEqual(view.pair,[3,2])
        view.toggle_auto_pair()
        place((8,0))
        self.assertEqual(view.pair,[3,2])
        state.feed("tick 2 belt none")
        self.assertFalse(place((8,0)))

    def test_road_auto_pair_requires_an_occupied_vehicle(self):
        panel,view,state=self.p,self.v,self.s
        panel.preview=None
        panel.watch.survey=state
        panel.watch.closed=False
        state.feed("site 'Road test' loaded in 1 ms")
        panel.points.update({1:(0,0,2),2:(10,0,3),3:(20,0,5)})
        view.sync()
        view.pair=[1,2]
        reading="mod gradeassist_crawler: print: Grade Assist v1 | Instance test | Occupied {} | Ground 4.00 m | X 15.00 m | Z 0.00 m"
        state.feed(reading.format(0))
        view.poll()
        self.assertEqual(view.pair,[1,2])
        state.feed(reading.format(1))
        view.poll()
        self.assertEqual(view.pair,[2,3])

    def test_road_overview_picker_uses_chainage_and_keeps_single_pair(self):
        panel,view=self.p,self.v
        panel.points.update({1:(0,0,2),2:(10,0,3),3:(10,10,5),4:(30,10,6)})
        view.pair=[1,2]
        view.switch_overview()
        self.assertEqual(view.overview_endpoints,(1,4))
        self.assertEqual(view.route.stations,(0,10,20,40))
        self.assertAlmostEqual(view.route.project((10,7))[0],17)
        view.choose(0)
        circle,=panel.c.find_withtag("overview_stake_2")
        left,top,right,bottom=panel.c.coords(circle)
        panel.press(SimpleNamespace(x=(left+right)/2,y=(top+bottom)/2))
        self.assertEqual(view.overview_endpoints,(2,4))
        self.assertEqual(view.route.stations,(0,10,30))
        view.swap()
        self.assertEqual(view.route.stations,(0,20,30))
        view.full_road()
        panel.disabled.add((True,panel.state.site,panel.state.area,2))
        view.refresh()
        self.assertEqual(view.route.connected,(False,False,True))
        self.assertEqual(tuple(row[3] for row in view.route.samples(20)),(None,None,5.,6.))
        panel.disabled.clear()
        view.switch_overview()
        self.assertEqual(view.pair,[1,2])

    def test_road_overview_uses_live_heights_at_each_intermediate_stake(self):
        panel,view,state=self.p,self.v,self.s
        panel.preview=None
        panel.watch.survey=state
        panel.watch.closed=False
        state.feed("site 'Road test' loaded in 1 ms")
        panel.points.update({1:(0,0,2),2:(10,0,7),3:(10,10,3)})
        view.switch_overview()
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        request,response=root/"request.txt",root/"response.txt"
        with patch.object(view,"can_scan_live",return_value=True), patch("live_profile.AREA_REQUEST",request), patch("live_profile.AREA_RESPONSE",response):
            view.poll()
            token,*coords=request.read_text(encoding="ascii").split()
            pairs=list(zip(map(float,coords[::2]),map(float,coords[1::2])))
            self.assertIn((10.,0.),pairs)
            self.assertNotIn((5.,5.),pairs)
            response.write_text(f"{token} "+",".join(["4.5"]*len(pairs)),encoding="ascii")
            view.poll()
            rows,stamp=view.overview_profile()
            self.assertIsNotNone(stamp)
            self.assertIn((10.,4.5,7.),rows)
            self.assertIn((20.,4.5,3.),rows)
            view.choose(0)
            view.pick(2)
            self.assertEqual(view.overview_profile(),([],None))

    def test_pad_uses_stake_marks_snapshot_and_live_vehicle(self):
        state,panel,view=self.s,self.p,self.v
        panel.watch.survey=state
        panel.preview=None
        panel.watch.closed=False
        state.site="Pad test"
        state.feed("tick 1 sticks read as pad, area 0")
        for key,(x,z) in enumerate([(6,0),(10,0),(10,4),(6,4)],1):
            state.feed(f"tick 2 stick {key} planted at ({x}, {z}), mark 32.000 m, area 0")
        path=Path(self.enterContext(tempfile.TemporaryDirectory()))/"ground.overlay"
        tile=b"".join(struct.pack("<f28x",31 if i%32<28 else 33) for i in range(1024))
        packed=zlib.compress(tile)
        path.write_bytes(b"DIGOVRLY"+struct.pack("<I4xf",36,.25)
                         +struct.pack("<ii3sII",0,0,b"\1\0\0",len(packed),len(tile))+packed)
        state.capture_path=path
        view.sync()
        view.job.result(timeout=5)
        view.poll()
        self.assertEqual(len(view.data),256)
        self.assertEqual(sum(row[2] is None for row in view.data),128)
        self.assertEqual(view.pad.area,16)
        self.assertEqual(len(panel.c.find_withtag("pad_sample")),128)
        state.dozer=(9,2,31.5)
        panel.draw()
        self.assertTrue(panel.c.find_withtag("pad_vehicle"))
        labels=[panel.c.itemcget(i,"text") for i in panel.c.find_all() if panel.c.type(i)=="text"]
        self.assertIn("Fill 0.50 m",labels)
        self.assertIn("Target slope 0.00%",labels)
        self.assertIn("Dump  •  8.0/16.0 m² sampled (50.0%)",labels)
        self.assertIn("Level estimate needs full coverage",labels)
        self.assertIsNone(view.volume.balanced_height)
        self.assertIn(f"Est. cut {view.volume.cut:.2f} m³",labels)
        self.assertIn(f"Est. fill {view.volume.fill:.2f} m³",labels)
        self.assertAlmostEqual(view.volume.cut,4.,delta=.2)
        self.assertAlmostEqual(view.volume.fill,4.,delta=.2)
        self.assertTrue(all(panel.c.bbox(i)[2]<=408 for i in panel.c.find_all() if panel.c.type(i)=="text"))
        panel.group(1)
        self.assertFalse(view.is_pad)
        self.assertFalse(panel.c.find_withtag("pad_outline"))
        panel.group(-1)
        self.assertTrue(view.is_pad)
        self.assertEqual(view.capture,path)
        view.switch()
        panel.toggle(4)
        view.switch()
        self.assertEqual(view.pad.area,8)

    def test_sloped_concave_pad_and_crossed_perimeter(self):
        pad=build_pad(tuple(enumerate((x,z,10+x/2+z/4)
                                      for x,z in [(0,0),(0,4),(2,2),(4,4),(4,0)])))
        self.assertEqual(pad.area,12)
        self.assertAlmostEqual(pad.target(1,1),10.75)
        for slope in pad.slope:
            self.assertAlmostEqual(slope,55.9016994)
        self.assertIsNone(pad.target(2,3))
        for _,(x,z,target) in pad.stakes:
            self.assertAlmostEqual(pad.target(x,z),target)
        with self.assertRaisesRegex(ValueError,"around the edge"):
            build_pad(tuple(enumerate([(0,0,1),(4,4,1),(4,0,1),(0,4,1)])))

    def test_balanced_height_weights_ground_by_area_independently_of_marks(self):
        readings=[(35.,1.,30.),(25.,3.,34.)]
        self.assertEqual(accumulate(readings,4.).balanced_height,33.)
        balanced=accumulate(((33.,area,height) for _,area,height in readings),4.)
        self.assertEqual(balanced.cut,balanced.fill)

    def test_road_samples_both_sides_of_the_slope(self):
        class Ground:
            def height(self,x,z):
                if abs(z)>=1:
                    return None
                return 10+x/2+(1 if z<0 else -2)

        a,b=(0,0,10),(4,0,12)
        expected=Earthwork(4.,8.,16.,8.,512)
        for start,end in ((a,b),(b,a)):
            self.assertEqual(road_earthwork(Ground(),start,end,4.),expected)

    def test_live_area_rejects_mismatched_and_expires_old_frames(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        request,response=root/"request.txt",root/"response.txt"
        live=LiveEarthwork()
        road=(1,"Road",((0,0,10),(4,0,10),2))
        pad=(1,"Pad",build_pad(tuple(enumerate(((0,0,10),(4,0,10),(0,4,10))))))
        with patch("live_profile.AREA_REQUEST",request),patch("live_profile.AREA_RESPONSE",response):
            live.update(road)
            for height,cut,fill in [(11.,8.,0.),(9.5,0.,4.)]:
                values=",".join([str(height)]*len(live.samples))
                response.write_text(f"{live.token} {values}",encoding="ascii")
                live.update(road)
                self.assertAlmostEqual(live.volume.cut,cut)
                self.assertAlmostEqual(live.volume.fill,fill)
            live.update(pad)
            self.assertIsNone(live.volume)
            self.assertTrue(request.read_text().startswith(live.token))
            values=",".join(["-"]*len(live.samples))
            response.write_text(f"{live.token} {values}",encoding="ascii")
            live.update(pad)
            self.assertEqual(live.volume.covered,0.)
            with patch("live_profile.time.time_ns",return_value=time.time_ns()+9_000_000_000):
                live.update(pad)
                self.assertIsNone(live.volume)

    def test_earthwork_on_separate_dozer_slope_save(self):
        path=next(HOME.glob("*/saves/player-gradeassist_dozer_test.4.save"),None)
        if path is None:
            self.skipTest("Separate dozer slope save unavailable")
        self.s.load(path)
        p,v=self.p,self.v
        v.sync()
        for i,k in enumerate((2,3)):
            v.choose(i)
            v.pick(k)
        v.job.result(timeout=10)
        v.poll()
        six_metres=v.volume
        self.assertAlmostEqual(six_metres.area,231.42,places=1)
        self.assertAlmostEqual(six_metres.covered,six_metres.area)
        self.assertAlmostEqual(six_metres.cut,22.59,delta=.75)
        self.assertAlmostEqual(six_metres.fill,52.98,delta=.75)
        with patch("terrain_view.simpledialog.askfloat",return_value=12.):
            v.edit_road_width()
        v.job.result(timeout=10)
        v.poll()
        self.assertEqual(v.road_width,12.)
        self.assertAlmostEqual(v.volume.area,2*six_metres.area)
        self.assertGreater(v.volume.fill,six_metres.fill)
        v.choose(0)
        v.pick(1)
        v.choose(1)
        v.pick(2)
        v.job.result(timeout=10)
        v.poll()
        self.assertGreater(v.volume.covered,0)
        self.assertLess(v.volume.covered,v.volume.area)

        # A level pad laid out over the saved ramp in the test panel only.
        points={k:(x,z,32.) for k,(x,z) in enumerate([(54,58),(58,58),(58,69),(54,69)],1)}
        self.s.groups[1]=("Pad",points)
        p.group(1)
        v.job.result(timeout=10)
        v.poll()
        self.assertEqual(v.volume.area,44.)
        self.assertAlmostEqual(v.volume.covered,44.)
        self.assertAlmostEqual(v.volume.cut,1.62,places=1)
        self.assertAlmostEqual(v.volume.fill,14.,places=1)
        labels=[p.c.itemcget(i,"text") for i in p.c.find_all() if p.c.type(i)=="text"]
        self.assertIn("Save  •  44.0/44.0 m² sampled (100.0%)",labels)
        self.assertIn("No-import level 31.71 m",labels)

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
