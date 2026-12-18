import gc
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from panel import Panel, neighbours, project, map_position, tk, W, H, CYAN, GOLD
from survey import Survey
from topography import scan
from terrain_view import snapshot


class PanelTests(unittest.TestCase):
    def setUp(self):
        # Collect earlier Tk interpreters on the Tk thread before a terrain worker runs.
        gc.collect()
        r=tk.Tk()
        r.withdraw()
        self.addCleanup(r.destroy)
        settings=Path(self.enterContext(tempfile.TemporaryDirectory()))/"display.json"
        with patch("terrain_view.TerrainView.restore",return_value=False),patch("panel.DEFAULT_TEXT_SIZE",100),patch("panel.DISPLAY_SETTINGS",settings):
            self.p=p=Panel(r)
        self.addCleanup(p.terrain.worker.shutdown)
        p.preview=Survey()
        p.points.update({17:(1,0,2),18:(0,0,1),20:(-2,0,0),24:(-3,0,0)})
        p.select(18)

    def test_connections(self):
        p=self.p
        self.assertEqual(neighbours(p.points,18),[(17,CYAN),(20,GOLD)])
        p.toggle(20)
        self.assertTrue(p.excluded(20))
        self.assertEqual(len(p.points),4)
        self.assertNotIn(24,dict(neighbours(p.points,18)))
        p.cycle(1)
        self.assertEqual(p.selected,24)
        p.reset()
        self.assertFalse(p.excluded(20))

    def test_available_app_update_opens_release_page(self):
        p=self.p
        p.app_release="v0.7-preview.4"
        p.draw()
        labels=[p.c.itemcget(item,"text") for item in p.c.find_all() if p.c.type(item)=="text"]
        self.assertIn("Update available",labels)
        p.press(SimpleNamespace(x=173,y=20))
        self.assertTrue(p.app_updates_open)
        with patch("panel.webbrowser.open") as open_page:
            p.press(SimpleNamespace(x=240,y=189))
            open_page.assert_called_once_with(
                "https://github.com/Blacknight78/GradeAssist/releases/tag/v0.7-preview.4")

    def test_orbit(self):
        p=self.p
        p.aim(20,False,False)
        self.assertEqual(p.selected,18)
        for yaw in (0,1,2,3):
            self.assertEqual(project(p.points[20],p.center,yaw,.7,50),(W/2,205))
        p.toggle(20)
        self.assertEqual(p.target,18)
        p.group(1)
        self.assertIsNone(p.selected)
        p.group(-1)
        self.assertEqual(p.selected,17)

    def test_overlap(self):
        p=self.p
        for k in p.points:
            p.points[k]=(0,0,0)
        p.select(18)
        boxes=[p.c.bbox(i) for i in p.c.find_all() if p.c.type(i)=="text" and p.c.itemcget(i,"text") in ("17","18","20")]
        self.assertEqual(len(set(boxes)),3)

    def test_live_dozer_in_stick_view(self):
        p=self.p
        p.watch.survey=p.state
        p.watch.closed=False
        p.preview=None
        p.state.dozer=(.6,-.5,1.2)
        p.select(18)
        camera=p.center,p.yaw,p.tilt,p.scale
        for dozer in [(.6,-.5,1.2),(-.6,.5,1.2)]:
            p.state.dozer=dozer
            p.draw()
            marker,=p.c.find_withtag("stick_dozer")
            x,y=map_position(dozer,*camera)
            self.assertEqual(p.c.coords(marker)[:2],[x,y-7])
            self.assertEqual((p.center,p.yaw,p.tilt,p.scale),camera)
        p.state.dozer=(200,-250,2)
        p.draw()
        self.assertFalse(p.c.find_withtag("stick_dozer"))
        self.assertTrue(p.c.find_withtag("stick_dozer_edge"))
        p.aim(18,True,False)
        self.assertTrue(p.c.find_withtag("stick_dozer"))
        p.state.dozer=None
        p.draw()
        self.assertFalse(p.c.find_withtag("stick_dozer"))

    def test_grade_mark_does_not_displace_stake_on_position_map(self):
        p=self.p
        p.watch.survey=p.state
        p.watch.closed=False
        p.preview=None
        p.points[18]=(68.23,14.14,32.98)
        p.state.dozer=(68.23,14.14,30.00)
        p.select(18)
        marker,=p.c.find_withtag("stick_dozer")
        self.assertEqual(p.c.coords(marker)[:2],[W/2,198])
        p.yaw=.75
        p.scale=80
        p.draw()
        marker,=p.c.find_withtag("stick_dozer")
        self.assertEqual(p.c.coords(marker)[:2],[W/2,198])

    def test_contours_keep_unsampled_ground_blank(self):
        with tempfile.TemporaryDirectory() as folder,patch("topography.Ground") as ground:
            path=Path(folder)/"slope.save"
            path.touch()
            ground.return_value.height.side_effect=lambda x,z: x/2 if x!=0 else None
            patch_data=scan((snapshot(path),1,0,0))
            self.assertTrue(patch_data.grid and patch_data.contours and patch_data.faces)
            for a,b in patch_data.grid+patch_data.contours:
                self.assertGreater(a[0]*b[0],0)
            for a,b in patch_data.contours:
                self.assertAlmostEqual(a[0],b[0])
                self.assertEqual(a[2]%patch_data.interval,0)
            for face in patch_data.faces:
                self.assertTrue(all(x<0 for x,_,_ in face) or all(x>0 for x,_,_ in face))
            self.assertEqual(patch_data.ground_at(2.5,1.75),1.25)
            self.assertIsNone(patch_data.ground_at(.5,.5))
            p=self.p
            with patch.object(p.topography,"update",return_value=(patch_data,"Saved terrain")):
                p.press(SimpleNamespace(x=232,y=305))
                faces=p.c.find_withtag("terrain_mesh")
                self.assertTrue(faces)
                previous=p.c.coords(faces[0])
                p.yaw=.75
                p.draw()
                face=p.c.find_withtag("terrain_mesh")[0]
                self.assertNotEqual(p.c.coords(face),previous)
                p.press(SimpleNamespace(x=146,y=305))
                self.assertFalse(p.c.find_withtag("terrain_mesh"))

    def test_follow_frames_dozer_and_nearest_enabled_stakes(self):
        p=self.p
        p.watch.survey=p.state
        p.watch.closed=False
        p.preview=None
        p.points.update({25:(200,250,5),26:(210,245,0),27:(225,230,8)})
        p.state.dozer=(0,0,1)
        p.toggle(27)
        p.press(SimpleNamespace(x=295,y=100))
        self.assertTrue(p.follow_dozer)
        start=p.center
        p.state.dozer=(228,226,8)
        p.draw()
        self.assertNotEqual(p.center,start)
        self.assertEqual(p.selected,18)
        self.assertTrue(p.c.find_withtag("stick_dozer"))
        labels={p.c.itemcget(i,"text") for i in p.c.find_all() if p.c.type(i)=="text"}
        self.assertTrue({"17","25","26"}<=labels)
        self.assertNotIn("27",labels)
        center=p.center
        p.state.dozer=None
        p.draw()
        self.assertEqual(p.center,center)
        self.assertFalse(p.c.find_withtag("stick_dozer"))
        p.press(SimpleNamespace(x=295,y=100))
        self.assertFalse(p.follow_dozer)
        self.assertEqual(p.center,p.points[18])

    def test_text_size_scales_controls_and_survives_reopen(self):
        p=self.p
        size=max(p.text_sizes)
        with tempfile.TemporaryDirectory() as folder,patch("panel.DISPLAY_SETTINGS",Path(folder)/"display.json"):
            self.assertTrue(p.c.find_withtag("settings_gear"))
            p.press(SimpleNamespace(x=306,y=20))
            self.assertTrue(p.display_open)
            self.assertTrue(any(p.c.itemcget(item,"text")=="Settings"
                                for item in p.c.find_all() if p.c.type(item)=="text"))
            p.press(SimpleNamespace(x=52+76*p.text_sizes.index(size),y=153))
            self.assertTrue(p.display_open)
            self.assertEqual(p.text_size,size)
            self.assertEqual(int(p.c["width"]),round(W*size/100))
            self.assertEqual(int(p.c["height"]),round(H*size/100))
            p.press(SimpleNamespace(x=p.pixels(62),y=p.pixels(513)))
            self.assertFalse(p.display_open)
            p.press(SimpleNamespace(x=p.pixels(265),y=p.pixels(59)))
            self.assertTrue(p.terrain.active)
            with patch.object(p.terrain,"inspect") as inspect:
                p.hover(SimpleNamespace(x=p.pixels(200),y=p.pixels(240)))
                inspect.assert_called_once_with(200)
            reopened=Panel(p.root)
            self.addCleanup(reopened.terrain.worker.shutdown)
            self.assertEqual(reopened.text_size,size)

    def test_hover_help_survives_redraw_and_can_be_disabled(self):
        p=self.p
        with tempfile.TemporaryDirectory() as folder,patch("panel.DISPLAY_SETTINGS",Path(folder)/"display.json"):
            p.set_text_size(max(p.text_sizes))
            p.hover(SimpleNamespace(x=p.pixels(170),y=p.pixels(345)))
            self.assertIn("Target elevation",p.tips.message)
            self.assertFalse(p.c.find_withtag("tooltip"))
            done=tk.BooleanVar(master=p.root,value=False)
            with patch.object(p.watch,"poll",return_value=False):
                p.root.after(720,done.set,True)
                p.root.wait_variable(done)
            self.assertTrue(p.c.find_withtag("tooltip"))
            p.draw()
            self.assertTrue(p.c.find_withtag("tooltip"))
            p.tips.clear()
            self.assertFalse(p.c.find_withtag("tooltip"))
            p.display()
            p.press(SimpleNamespace(x=p.pixels(100),y=p.pixels(373)))
            self.assertFalse(p.tips.enabled)
            p.hover(SimpleNamespace(x=p.pixels(306),y=p.pixels(20)))
            self.assertIsNone(p.tips.timer)
            reopened=Panel(p.root)
            self.addCleanup(reopened.terrain.worker.shutdown)
            self.assertFalse(reopened.tips.enabled)
            self.assertEqual(reopened.text_size,p.text_size)
