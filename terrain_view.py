"""Embedded terrain profile with read-only, asynchronous save sampling."""
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, simpledialog
import json
import math
import struct
from zipfile import BadZipFile
from terrain_scan import Ground
from earthwork import pad_earthwork, road_earthwork
from live_profile import LiveArea, LiveEarthwork, LiveProfile, read_player_position
from live_setup import current_game, plugin_path
from pad import build_pad, sample_grid
from road_overview import RoadRoute
from survey import HOME, measure

GREEN="#74e3ac"
AMBER="#ffca64"
DIM="#bfd3de"
LIGHT="#eff7fc"
RED="#ff9881"
DOZER_COLOR="#69dcff"
PLAYER_COLOR="#f5acfa"
FILL="#82baff"
PAD_MAP=(12,148,396,350)
LEFT,RIGHT,TOP,BOTTOM=57,388,185,300
SELECTION_FILE=HOME/"grade-assist-selection.json"
DUMP_TIP="Open a terrain snapshot from an F8 debug dump. The graph stays on that snapshot until you leave dump mode."
SAVE_TIP="Leave dump mode. Use live terrain when available, or fall back to the latest local save."
RESCAN_TIP="Read the current terrain source again. This button does not save the game or take a dump."
TARGET_TIP="Planned elevation from the grade-stick height marks, in metres."


def save_selection(path, group, endpoints):
    settings={"save":str(path),"group":group,"endpoints":endpoints}
    contents=json.dumps(settings)
    if SELECTION_FILE.exists() and SELECTION_FILE.read_text(encoding="utf-8")==contents:
        return
    temporary=SELECTION_FILE.with_suffix(".tmp")
    temporary.write_text(contents,encoding="utf-8")
    temporary.replace(SELECTION_FILE)


def snapshot(path):
    stat=path.stat()
    return path,stat.st_mtime_ns,stat.st_size


def sample(key):
    source,a,b,width=key
    path=source[0]
    ground=Ground(path) if path.suffix.lower()==".save" else Ground.from_capture(path)
    rows=[(d,h) for d,h,_ in ground.profile(a,b)]
    volume=road_earthwork(ground,a,b,width)
    if snapshot(path)!=source:
        raise ValueError("Save changed during scan")
    return rows,volume


def sample_pad(key):
    source,pad=key
    path=source[0]
    ground=Ground(path) if path.suffix.lower()==".save" else Ground.from_capture(path)
    rows=sample_grid(pad,ground)
    volume=pad_earthwork(ground,pad)
    if snapshot(path)!=source:
        raise ValueError("Save changed during scan")
    return rows,volume


def sample_overview(key):
    source,route=key
    path=source[0]
    ground=Ground(path) if path.suffix.lower()==".save" else Ground.from_capture(path)
    rows=[(d,ground.height(x,z) if x is not None else None,target)
          for d,x,z,target in route.samples(max(.25,route.length/12000))]
    if snapshot(path)!=source:
        raise ValueError("Save changed during scan")
    return rows,None


def pad_action(delta):
    if delta is None:
        return "No ground data",DIM
    if abs(delta)<.005:
        return "On grade",GREEN
    action,color=("Fill",FILL) if delta>0 else ("Cut",RED)
    return f"{action} {abs(delta):.2f} m",color


def road_position(a,b,run,point):
    dx,dz=(b[0]-a[0])/run,(b[1]-a[1])/run
    x,z=point[:2]
    x,z=x-a[0],z-a[1]
    return x*dx+z*dz,abs(x*dz-z*dx)


def road_location(distance,run):
    if distance<0:
        return f"{-distance:.1f} m before A"
    if distance>run:
        return f"{distance-run:.1f} m past B"
    return f"{distance:.1f} m from A"


class TerrainView:
    def __init__(self,panel):
        self.p=panel
        self.active=False
        self.context=None
        self.pair=[None,None]
        self.picker=None
        self.page=0
        self.worker=ThreadPoolExecutor(max_workers=1)
        self.job=self.key=None
        self.data=[]
        self.volume=None
        self.road_width=6.
        self.index=0
        self.message=""
        self.tick=0
        self.fresh=False
        self.capture=None
        self.last_capture=None
        self.live=LiveProfile()
        self.live_earthwork=LiveEarthwork()
        self.live_game=current_game()
        self.pad=None
        self.pad_cursor=None
        self.player_position=None
        self.auto_pair=True
        self.follow_position=None
        self.overview=False
        self.overview_range=None
        self.route=None
        self.live_overview=LiveArea()
        self.live_route_samples=()

    @property
    def is_pad(self):
        state=self.p.state
        return state.groups[state.area][0]=="Pad"

    @property
    def overview_endpoints(self):
        ids=[k for k in sorted(self.p.points) if not self.p.excluded(k)]
        if self.overview_range and all(k in ids for k in self.overview_range):
            return self.overview_range
        return (ids[0],ids[-1]) if len(ids)>=2 else (None,None)

    def restore(self):
        state=self.p.state
        if self.p.preview or state.save_path is None:
            return False
        try:
            settings=json.loads(SELECTION_FILE.read_text(encoding="utf-8"))
            if settings["save"]!=str(state.save_path) or settings["group"]!=state.area:
                return False
            endpoints=settings["endpoints"]
            if len(endpoints)!=2:
                return False
            keys=[]
            for key,x,z in endpoints:
                if key not in self.p.points or self.p.excluded(key):
                    return False
                if math.dist((x,z),self.p.points[key][:2])>.02:
                    return False
                keys.append(key)
            if keys[0]==keys[1]:
                return False
        except (OSError,ValueError,TypeError,KeyError):
            return False
        self.pair=keys
        return True

    def remember(self):
        state=self.p.state
        if self.p.preview or state.save_path is None:
            return
        try:
            endpoints=[] if None in self.pair else [
                (key,*self.p.points[key][:2]) for key in self.pair]
            save_selection(state.save_path,state.area,endpoints)
        except OSError:
            pass

    def sync(self):
        p=self.p
        s=p.state
        context=((p.token,id(s)),s.area)
        if self.context!=context:
            if self.context is None or self.context[0]!=context[0]:
                self.capture=None
                self.last_capture=None
            self.context=context
            self.pair=[None,None]
            self.overview_range=None
            self.follow_position=None
            self.picker=None
            self.last_event=s.selection_event if self.restore() else None
            if None not in self.pair:
                self.active=True
            self.fresh=False
        if s.capture_path!=self.last_capture:
            self.last_capture=s.capture_path
            if s.capture_path is not None:
                self.capture=s.capture_path
        if self.is_pad:
            self.last_event=s.selection_event
            self.picker=None
            if self.active:
                self.refresh()
            return
        if self.last_event!=s.selection_event:
            self.last_event=s.selection_event
            picks=[i for i in s.picks[s.area] if i in p.points and not p.excluded(i)]
            if picks and self.fresh:
                self.pair=[picks[-1],None]
                self.fresh=False
            elif picks and self.active and self.pair[0] is not None and self.pair[1] is None:
                if picks[-1]!=self.pair[0]:
                    self.pair[1]=picks[-1]
            elif picks:
                self.pair=(picks+[None])[:2]
            if not self.overview:
                self.picker=None
        previous=self.pair
        self.pair=[k if k in p.points and not p.excluded(k) else None for k in self.pair]
        if self.active and (None not in self.pair or previous!=self.pair):
            self.remember()
        if self.active:
            self.refresh()

    def switch(self):
        self.active=not self.active
        self.picker=None
        if self.active:
            self.sync()
            k=self.p.selected
            if (not self.is_pad and not self.overview and None in self.pair and k in self.p.points
                    and not self.p.excluded(k) and k not in self.pair and not self.fresh):
                self.pair=[k,None]
            self.refresh()
        self.p.draw()

    def refresh(self,force=False):
        p=self.p
        path=self.capture or p.state.save_path
        key=None
        self.pad=None
        self.route=None
        reason="Select two different sticks"
        scanner=sample
        if self.is_pad:
            scanner=sample_pad
            try:
                if p.state.area in p.state.partial:
                    raise ValueError("Waiting for the full pad group")
                stakes=tuple((k,point) for k,point in sorted(p.points.items()) if not p.excluded(k))
                self.pad=build_pad(stakes)
                if path is None:
                    reason="Save or take a debug dump for ground data"
                else:
                    key=(snapshot(path),self.pad)
            except ValueError as error:
                reason=str(error)
            except OSError:
                reason="Terrain snapshot unavailable"
        elif self.overview:
            scanner=sample_overview
            ends=self.overview_endpoints
            if p.state.area in p.state.partial:
                reason="Waiting for the full road group"
            elif None not in ends:
                self.route=RoadRoute.build(p.points,ends,p.excluded)
                if path is None:
                    reason="Waiting for live ground, a save or a debug dump"
                elif any(self.route.connected):
                    try:
                        key=(snapshot(path),self.route)
                    except OSError:
                        reason="Terrain snapshot unavailable"
        elif None not in self.pair:
            a,b=(p.points[k] for k in self.pair)
            if measure(a,b)[2] is None:
                reason="Sticks share the same position"
            elif path is None:
                reason="Waiting for a local save"
            else:
                try:
                    key=(snapshot(path),a,b,self.road_width)
                except OSError:
                    reason=("Debug dump unavailable" if self.capture else
                            "Save unavailable • waiting for update")
        if key==self.key and not force:
            if key is None:
                self.message=reason
            return
        if self.job:
            self.job.cancel()
        self.key=key
        self.data=[]
        self.volume=None
        self.pad_cursor=None
        self.message=reason if not key else "Reading terrain…"
        self.job=self.worker.submit(scanner,key) if key else None

    def poll(self):
        if not self.active:
            self.live_earthwork.update(None)
            self.live_overview.update(None)
            self.player_position=None
            self.follow_position=None
            return
        p=self.p
        player_position=None
        if not p.preview and not p.watch.closed and p.state.grade_stick_in_hand:
            player_position=read_player_position()
        player_changed=player_position!=self.player_position
        self.player_position=player_position
        pair_changed=False
        if not (self.is_pad or self.overview or p.preview or p.watch.closed):
            reading=p.state.vehicles.get(p.state.active_vehicle)
            point=player_position
            if point is None and reading and reading.occupied:
                point=reading.position[:2]
            if point is None:
                self.follow_position=None
            elif self.follow_position is None or math.dist(point,self.follow_position) >= .15:
                self.follow_position=point
                pair_changed=self.follow_road_pair(point)
        target=None
        area_target=self.area_target()
        if area_target and not self.is_pad:
            a,b=(self.p.points[k][:2] for k in self.pair)
            target=(self.context,a,b)
        line_changed=self.live.update(target)
        area_changed=self.live_earthwork.update(area_target)
        route=self.route if self.overview and self.can_scan_live() else None
        route_target=(self.context,route) if route else None
        coords=()
        if route_target!=self.live_overview.target:
            count=sum(route.connected) if route else 0
            budget=1536-2*count
            self.live_route_samples=(tuple(route.samples(max(.25,route.length/budget)))
                                     if count and budget>0 else ())
            coords=tuple((x,z) for _,x,z,_ in self.live_route_samples if x is not None)
        overview_changed=self.live_overview.update(route_target,coords)
        if area_changed and self.pad_cursor is not None:
            point=self.pad_cursor[:2]
            self.pad_cursor=next((row for row in self.pad_rows if row[:2]==point),None)
        if line_changed or area_changed or overview_changed or player_changed or pair_changed:
            self.p.draw()
        self.tick+=1
        if self.tick%4==0:
            previous=self.key
            self.refresh()
            if previous!=self.key:
                self.p.draw()
        if self.job and self.job.done():
            try:
                self.data,self.volume=self.job.result()
                self.index=len(self.data)//2
                self.message=""
            except (OSError,ValueError,struct.error,OverflowError,BadZipFile):
                self.message=("Cannot read terrain from this dump" if self.capture else
                              "Cannot read terrain • save again and retry")
            self.job=None
            self.p.draw()

    def follow_road_pair(self,point):
        p=self.p
        if not self.auto_pair or self.picker is not None or None in self.pair or p.state.area in p.state.partial:
            return False
        ids=sorted(p.points)
        i,j=(ids.index(k) for k in self.pair)
        if abs(i-j)!=1:
            return False
        a,b=(p.points[k] for k in self.pair)
        run=math.dist(a[:2],b[:2])
        if run<=1e-6:
            return False
        distance,offset=road_position(a,b,run,point)
        best=math.hypot(offset,max(0.,-distance,distance-run))
        next_pair=None
        direction=j-i
        for start,end in ((i-direction,i),(j,j+direction)):
            if not (0<=start<len(ids) and 0<=end<len(ids)):
                continue
            candidate=[ids[start],ids[end]]
            if any(p.excluded(k) for k in candidate):
                continue
            a,b=(p.points[k] for k in candidate)
            length=math.dist(a[:2],b[:2])
            if length<=1e-6:
                continue
            distance,offset=road_position(a,b,length,point)
            # Keep the current pair at a shared stake and through small position fluctuations.
            margin=min(.5,length/4)
            if margin<=distance<=length and offset<=self.road_width/2 and offset+margin<best:
                best=offset+margin
                next_pair=candidate
        if next_pair is None:
            return False
        self.pair=next_pair
        self.remember()
        self.refresh()
        return True

    def toggle_auto_pair(self):
        self.auto_pair=not self.auto_pair
        self.follow_position=None
        self.p.draw()

    def can_scan_live(self):
        p=self.p
        return self.active and not (self.capture or p.preview or p.watch.closed) and plugin_path(self.live_game).is_file()

    def area_target(self):
        p=self.p
        if not self.can_scan_live() or (self.overview and not self.is_pad):
            return None
        if self.is_pad:
            return (self.context,"Pad",self.pad) if self.pad else None
        if None not in self.pair:
            a,b=(p.points[k] for k in self.pair)
            if measure(a,b)[2] is not None:
                return self.context,"Road",(a,b,self.road_width)
        return None

    @property
    def live_volume(self):
        if self.live_earthwork.volume is not None and self.live_earthwork.target==self.area_target():
            return self.live_earthwork.volume
        return None

    @property
    def pad_rows(self):
        return self.live_earthwork.rows if self.live_volume is not None else self.data

    def choose(self,side):
        self.picker=None if self.picker==side else side
        self.page=0
        self.p.draw()

    def pick(self,k):
        if self.overview:
            ends=list(self.overview_endpoints)
            ends[self.picker]=k
            self.overview_range=tuple(ends)
            self.picker=None
            self.refresh()
            self.p.draw()
            return
        self.fresh=False
        self.pair[self.picker]=k
        self.picker=None
        if None not in self.pair:
            self.remember()
        self.refresh()
        self.p.draw()

    def swap(self):
        if self.overview:
            self.overview_range=self.overview_endpoints[::-1]
            self.refresh()
            self.p.draw()
            return
        self.pair.reverse()
        if None not in self.pair:
            self.remember()
        self.refresh()
        self.p.draw()

    def clear(self):
        self.fresh=True
        self.pair=[None,None]
        self.picker=None
        self.remember()
        self.refresh()
        self.p.draw()

    def switch_overview(self):
        self.overview=not self.overview
        self.picker=None
        self.follow_position=None
        self.refresh()
        self.p.draw()

    def full_road(self):
        self.overview_range=None
        self.refresh()
        self.p.draw()

    def overview_profile(self):
        live=self.live_overview
        if not self.capture and live.target==(self.context,self.route) and live.heights:
            heights=iter(live.heights)
            return [(d,next(heights) if x is not None else None,target)
                    for d,x,_,target in self.live_route_samples],live.stamp
        return self.data,None

    def change_page(self,d):
        self.page+=d
        self.p.draw()

    def inspect(self,x=None,step=0):
        rows=self.overview_profile()[0] if self.overview else self.live.rows or self.data
        if not rows or self.picker is not None:
            return
        n=len(rows)-1
        if x is None:
            i=self.index+step
        else:
            run=self.route.length if self.overview and self.route else rows[-1][0]
            d=(x-LEFT)/(RIGHT-LEFT)*run
            i=min(range(n+1),key=lambda j:abs(d-rows[j][0]))
        i=max(0,min(i,n))
        if self.index!=i:
            self.index=i
            self.p.draw()

    def pad_transform(self):
        left,top,right,bottom=PAD_MAP
        x0,z0,x1,z1=self.pad.bounds
        scale=min((right-left-36)/(x1-x0),(bottom-top-32)/(z1-z0))
        return ((left+right)/2-scale*(x0+x1)/2,(top+bottom)/2-scale*(z0+z1)/2,scale)

    def inspect_pad(self,x,y):
        sample=None
        rows=self.pad_rows
        if self.pad and rows:
            ox,oy,scale=self.pad_transform()
            point=((x-ox)/scale,(y-oy)/scale)
            if self.pad.target(*point) is not None:
                sample=min(rows,key=lambda row:math.dist(row[:2],point))
        if sample!=self.pad_cursor:
            self.pad_cursor=sample
            self.p.draw()

    def edit_road_width(self):
        width=simpledialog.askfloat(
            "Road width","Full road width in metres (centred between the stakes)",
            parent=self.p.root,initialvalue=self.road_width,minvalue=.01,maxvalue=1000)
        if width is not None and math.isfinite(width) and width!=self.road_width:
            self.road_width=width
            self.refresh()
            self.p.draw()

    def draw_volume(self,y):
        t=self.p.text
        live=self.live_volume
        volume=live if live is not None else self.volume
        if volume is None:
            t(13,y,self.message or "Waiting for terrain",DIM,12,
              tip="Cut and fill need terrain heights from a live scan, a save or a debug dump.")
            return
        if volume.readings:
            t(13,y,f"Est. cut {volume.cut:,.2f} m³",RED,13,bold=True,
              tip="Estimated cubic metres to remove from ground above the target in the sampled area.")
            t(395,y,f"Est. fill {volume.fill:,.2f} m³",FILL,13,"e",True,
              tip="Estimated cubic metres to add where the sampled ground is below the target.")
        else:
            t(13,y,"No ground data for cut and fill",DIM,13)
        source="Live" if live is not None else "Dump" if self.capture else "Save"
        percent=100*volume.covered/volume.area
        percent_label="<100%" if 99.95<=percent<99.999999 else f"{percent:.1f}%"
        area=f"{volume.covered:,.1f}/{volume.area:,.1f} m²"
        coverage_color=AMBER if percent<99.999999 else DIM
        t(13,y+20,f"{source}  •  {area} sampled ({percent_label})",coverage_color,12,
          tip="Terrain source and the area with readings, out of the total footprint. Gaps are omitted from the estimates.")
        return volume

    def draw_pad(self):
        p=self.p
        t,btn,c=p.text,p.button,p.c
        btn(139,509,128,"Open debug dump",self.open_capture,tip=DUMP_TIP)
        if self.capture:
            btn(306,509,89,"Use save",self.use_save,tip=SAVE_TIP)
        elif self.pad:
            btn(306,509,89,"Rescan",self.retry,tip=RESCAN_TIP)
        if self.pad is None:
            t(204,214,self.message or "Choose a pad group",LIGHT,16,"center",True)
            t(204,252,"Use the same group for all the corners.",DIM,13,"center")
            return
        pad=self.pad
        t(13,100,f"{pad.area:,.1f} m²   •   {len(pad.stakes)} stakes",LIGHT,15,bold=True,
          tip="Horizontal area inside the pad perimeter and the number of enabled stakes defining it.")
        marks=[point[2] for _,point in pad.stakes]
        low,high=min(marks),max(marks)
        target=f"Target {low:.2f} m" if high-low<.005 else f"Est. target {low:.2f}–{high:.2f} m"
        t(395,100,target,AMBER,12,"e",True,tip="Target pad elevation or the range of stake marks on a sloped pad.")
        t(13,127,"● Cut",RED,13,bold=True,tip="Red marks ground above the target. Remove dirt there.")
        t(78,127,"● Fill",FILL,13,bold=True,tip="Blue marks ground below the target. Add dirt there.")
        t(143,127,"● On grade",GREEN,13,bold=True,tip="Green marks ground within 5 mm of the target.")
        t(395,127,"+X →   +Z ↓",DIM,12,"e",tip="Game-world X increases to the right and Z increases downward.")
        p.tips.add(c.create_rectangle(*PAD_MAP,fill="#162b36",outline=""),
                   "Move the pointer over the pad to inspect how much to cut or fill at that point.")
        ox,oy,scale=self.pad_transform()
        def xy(x,z):
            return ox+scale*x,oy+scale*z

        edge=[coord for _,(x,z,_) in pad.stakes for coord in xy(x,z)]
        c.create_polygon(*edge,fill="#1e303b",outline="")
        rows=self.pad_rows
        valid=[target-ground for _,_,ground,target in rows if ground is not None]
        peak=max((abs(delta) for delta in valid),default=0.)
        for x,z,ground,target in rows:
            if ground is None:
                continue
            delta=target-ground
            color=pad_action(delta)[1]
            u,v=xy(x,z)
            radius=2 if peak==0 else 2+min(2,2*abs(delta)/peak)
            c.create_oval(u-radius,v-radius,u+radius,v+radius,fill=color,outline="",tags=("pad_sample",))
        c.create_line(*edge,*edge[:2],fill=AMBER,width=2,tags=("pad_outline",))
        for k,(x,z,_) in pad.stakes:
            u,v=xy(x,z)
            p.tips.add(c.create_oval(u-4,v-4,u+4,v+4,fill=LIGHT,outline="#101a22"),
                       "Grade-stick position at a pad corner.")
            t(u,v-12,f"#{k}",LIGHT,11,"center",True,tip="Grade-stick number at this pad corner.")
        if self.pad_cursor is not None:
            x,z,ground,target=self.pad_cursor
            u,v=xy(x,z)
            c.create_oval(u-6,v-6,u+6,v+6,outline=LIGHT,width=2)
            action,color=pad_action(None if ground is None else target-ground)
            t(13,369,action,color,14,bold=True,tip="Vertical difference between the sampled ground and the target here.")
            t(395,369,f"Target {target:.2f} m",AMBER,13,"e",tip=TARGET_TIP)
        elif valid:
            t(13,369,f"Max cut {max(0,-min(valid)):.2f} m     Max fill {max(0,max(valid)):.2f} m",LIGHT,14,bold=True,
              tip="Deepest cut and tallest fill found in the sampled pad, measured vertically.")
        volume=self.draw_volume(392)
        if volume is not None and volume.readings:
            balance=round(volume.fill-volume.cut,2)
            if balance>0:
                status,color=f"Extra dirt needed  {balance:,.2f} m³",FILL
            elif balance<0:
                status,color=f"Dirt left over  {-balance:,.2f} m³",RED
            else:
                status,color="Cut and fill balance",GREEN
            if volume.balanced_height is None:
                status+="  (sampled area)"
            t(13,435,status,color,14,bold=True,
              tip="Estimated fill minus cut. A shortage needs imported dirt. A surplus is dirt left over.")
        shallow,steep=pad.slope
        if low==high:
            slope="Target slope 0.00%"
        elif f"{shallow:.2f}"==f"{steep:.2f}":
            slope=f"Est. target slope {steep:.2f}%"
        else:
            slope=f"Est. target slopes {shallow:.2f}–{steep:.2f}%"
        if volume is None:
            t(13,483,slope,AMBER,12,tip="Planned slope of the pad surface from the stake height marks.")
        else:
            if volume.balanced_height is None:
                t(13,483,"Level estimate needs full coverage",DIM,12,
                  tip="Sample the entire pad to estimate a level height that balances cut and fill.")
            else:
                level=math.floor(volume.balanced_height*100+1e-8)/100
                t(13,483,f"No-import level {level:.2f} m",GREEN,13,bold=True,
                  tip="Estimated flat target height that uses the pad's own cut for fill. The stake heights stay as set in the game.")
            t(395,483,slope,AMBER,12,"e",tip="Planned slope or range of slopes across the pad surface.")
        if p.dozer is not None:
            x,z,ground=p.dozer
            target=pad.target(x,z)
            action="Outside pad"
            u,v=xy(x,z)
            left,top,right,bottom=PAD_MAP
            if left+7<=u<=right-7 and top+7<=v<=bottom-7:
                p.tips.add(c.create_polygon(u,v-7,u+7,v,u,v+7,u-7,v,fill=DOZER_COLOR,outline="#101a22",
                                            width=2,tags=("pad_vehicle",)),
                           "Live position of the tracked vehicle's ground sensor.")
            if target is not None:
                action=pad_action(target-ground)[0]
            if self.player_position is None:
                label=p.vehicle_readout
                t(13,458,f"◆ Live {label}  {ground:.2f} m",DOZER_COLOR,13,bold=True,
                  tip="Live ground elevation under the tracked vehicle's sensor.")
                t(395,458,action,DOZER_COLOR,13,"e",True,
                  tip="Cut or fill at the vehicle sensor when it is inside the pad.")
        if self.player_position is not None:
            x,z=self.player_position
            u,v=xy(x,z)
            left,top,right,bottom=PAD_MAP
            cx,cy=(left+right)/2,(top+bottom)/2
            fit=max(1.,abs(u-cx)/(cx-left-9),abs(v-cy)/(cy-top-9))
            u,v=cx+(u-cx)/fit,cy+(v-cy)/fit
            p.tips.add(c.create_oval(u-7,v-7,u+7,v+7,fill=PLAYER_COLOR,outline="#101a22",
                                     width=2,tags=("pad_player",)),
                       "Your position on foot. At the map edge, the marker shows your direction.")
            t(13,458,"● You  •  Grade sticks",PLAYER_COLOR,13,bold=True,
              tip="Your live position while on foot with the grade-stick tool equipped.")
            location="Off map" if fit>1 else "On pad" if pad.target(x,z) is not None else "Outside pad"
            t(395,458,location,PLAYER_COLOR,13,"e",True,tip="Your position relative to the pad perimeter and map edge.")

    def draw(self):
        if self.is_pad:
            self.draw_pad()
            return
        p=self.p
        t,btn,c=p.text,p.button,p.c
        ends=self.overview_endpoints if self.overview else self.pair
        labels=("Start","Finish") if self.overview else ("A","B")
        for i,k in enumerate(ends):
            label=labels[i]+"   "+(f"#{k}" if k else "Pick stick")+"   ▾"
            btn(12+220*i,84,163,label,lambda n=i:self.choose(n),AMBER if self.picker==i else LIGHT,
                tip="Choose the start stake." if i==0 else "Choose the finish stake.")
        if None not in ends:
            btn(183,84,41,"⇄",self.swap,tip="Reverse the measurement direction and the sign of the grade.")
        if self.picker is not None:
            ids=[k for k in sorted(p.points) if not p.excluded(k) and k!=ends[1-self.picker]]
            page_size=12 if self.overview else 24
            self.page=max(0,min(self.page,(len(ids)-1)//page_size))
            start=self.page*page_size
            t(14,139,f"Choose the {labels[self.picker].lower()} stake" if self.overview and ids else
              "Choose an enabled stick" if ids else "No other enabled sticks in this group",DIM)
            if self.overview and ids:
                self.draw_overview_map(ids,ends)
            top=312 if self.overview else 162
            for i,k in enumerate(ids[start:start+page_size]):
                btn(12+i%4*97,top+i//4*42,90,f"#{k}",lambda key=k:self.pick(key),tip="Use this stake as the endpoint.")
            if start:
                btn(12,430,85,"Previous",lambda:self.change_page(-1),tip="Show the previous page of stakes.")
            if start+page_size<len(ids):
                btn(310,430,85,"Next",lambda:self.change_page(1),tip="Show the next page of stakes.")
            btn(156,430,94,"Cancel",lambda:self.choose(self.picker),tip="Close the picker and keep your current endpoint.")
            return
        if self.overview:
            btn(12,509,78,"Full road",self.full_road,tip="Reset the overview to the first and last enabled stakes.")
            btn(96,509,85,"Single pair",self.switch_overview,tip="Return to the grade profile between two stakes.")
        else:
            btn(12,509,78,"New pair",self.clear,tip="Clear A and B so you can select a new pair.")
            btn(96,509,85,"Overview",self.switch_overview,AMBER,tip="Show the road through all intermediate stakes in placement order.")
        btn(187,509,113,"Open debug dump",self.open_capture,tip=DUMP_TIP)
        if self.capture:
            btn(306,509,89,"Use save",self.use_save,tip=SAVE_TIP)
        if self.overview:
            self.draw_overview()
            return
        btn(225,151,86,f"Width {self.road_width:g} m",self.edit_road_width,
            tip="Set the full width of the strip used for road volumes. The profile follows the centerline.")
        btn(316,151,80,"Auto pair on" if self.auto_pair else "Auto pair off",
            self.toggle_auto_pair,AMBER if self.auto_pair else LIGHT,
            tip="Automatically switch to the next connected section as you walk or drive.")
        if None in self.pair:
            t(204,214,"Choose two grade sticks",LIGHT,18,"center",True)
            t(204,253,"Enter height mode on each stick in the game",DIM,13,"center")
            t(204,276,"or use the A and B buttons above.",DIM,13,"center")
            t(204,321,"Both sticks must be in the same group.",DIM,12,"center")
            return
        a,b=(p.points[k] for k in self.pair)
        run,rise,grade=measure(a,b)
        if not self.capture:
            btn(306,509,89,"Rescan",self.retry,tip=RESCAN_TIP)
        if grade is None:
            t(204,260,"Sticks share the same position",AMBER,14,"center")
            return
        t(14,132,f"{run:.2f} m   /   {grade:+.2f}% grade",LIGHT,15,bold=True,
          tip="Horizontal distance and target grade from A to B. A 5% grade changes height by 5 m over 100 m.")
        t(393,132,f"Rise {rise:+.2f} m",DIM,13,"e",tip="Target height at B minus target height at A.")
        self.draw_volume(440)
        live_rows=self.live.rows if self.live.target and self.live.target[1:]==(a[:2],b[:2]) and not self.capture else []
        profile=live_rows or self.data
        dozer=p.dozer
        player=self.player_position
        if not profile and dozer is None and player is None:
            if self.message:
                t(204,260,self.message,AMBER,14,"center")
            return
        rows=[(d,h,a[2]+rise*d/run) for d,h in profile]
        stamp=self.live.stamp if live_rows else self.key[0][1] if self.key else None
        self.draw_road_graph(run,rows,[(0.,a[2],run,b[2])],stamp,bool(live_rows),
                             lambda point: road_position(a,b,run,point))

    def draw_overview_map(self,pickable,ends):
        p=self.p
        c,t=p.c,p.text
        pickable=set(pickable)
        ids=sorted(p.points)
        xs,zs=zip(*(p.points[k][:2] for k in ids))
        scale=min(350/max(1.,max(xs)-min(xs)),112/max(1.,max(zs)-min(zs)))
        mx,mz=(min(xs)+max(xs))/2,(min(zs)+max(zs))/2
        coords={k:(204+(x-mx)*scale,226+(z-mz)*scale) for k,(x,z) in zip(ids,zip(xs,zs))}
        c.create_rectangle(12,154,396,299,fill="#162b36",outline="")
        for a,b in zip(ids,ids[1:]):
            if not (p.excluded(a) or p.excluded(b)):
                c.create_line(*coords[a],*coords[b],fill=AMBER,width=2)
        for key,(x,z) in coords.items():
            color=PLAYER_COLOR if key in ends else LIGHT if key in pickable else DIM
            marker=c.create_oval(x-4,z-4,x+4,z+4,fill=color,outline="#101a22",
                                 tags=(f"overview_stake_{key}",))
            hint="Click to use this stake as the endpoint." if key in pickable else "This stake is unavailable for this endpoint."
            p.tips.add(marker,hint)
            t(x,z-10,f"#{key}",color,10,"center",True,tip=hint)
            if key in pickable:
                p.hot.append((x-9,z-15,x+9,z+8,lambda k=key:self.pick(k)))

    def draw_overview(self):
        t,btn=self.p.text,self.p.button
        route=self.route
        if route is None or not any(route.connected):
            reason=(self.message if route is None and self.p.state.area in self.p.state.partial else
                    "At least two connected stakes are needed")
            t(204,230,reason,AMBER,14,"center")
            return
        if not self.capture:
            btn(306,509,89,"Rescan",self.retry,tip=RESCAN_TIP)
        shown,total=sum(route.connected),len(route.connected)
        sections=f"{shown}" if shown==total else f"{shown}/{total}"
        t(14,132,f"{route.length:,.2f} m   /   {sections} section"+("" if total==1 else "s"),LIGHT,15,bold=True,
          tip="Distance measured along the road and the number of enabled sections in the selected range.")
        heights=[point[2] for _,point in route.stakes]
        t(393,132,f"Rise {heights[-1]-heights[0]:+.2f} m",DIM,13,"e",
          tip="Target height at the finish minus target height at the start.")
        targets=[(route.stations[i],heights[i],route.stations[i+1],heights[i+1])
                 for i,on in enumerate(route.connected) if on]
        rows,live_stamp=self.overview_profile()
        stamp=live_stamp if live_stamp is not None else self.key[0][1] if self.key else None
        self.draw_road_graph(route.length,rows,targets,stamp,live_stamp is not None,route.project,route)
        if rows:
            distance=rows[min(self.index,len(rows)-1)][0]
            i=min(bisect_right(route.stations,distance)-1,total-1)
            a,b=(key for key,_ in route.stakes[i:i+2])
            if route.connected[i]:
                grade=100*(heights[i+1]-heights[i])/(route.stations[i+1]-route.stations[i])
                t(14,441,f"#{a} → #{b}   {grade:+.2f}% grade",AMBER,13,bold=True,
                  tip="Target slope for the section under the inspection cursor.")
            else:
                t(14,441,f"#{a} → #{b}   Skipped section",DIM,13,bold=True)
        if shown!=total:
            t(14,462,"Skipped sections are left blank",DIM,12)

    def draw_road_graph(self,run,rows,targets,stamp,live,locate,route=None):
        p=self.p
        t,c=p.text,p.c
        dozer=p.dozer
        player=self.player_position
        valid=[target-h for _,h,target in rows if h is not None and target is not None]
        heights=[height for _,a,_,b in targets for height in (a,b)]
        heights.extend(h for _,h,_ in rows if h is not None)
        if dozer is not None:
            heights.append(dozer[2])
        lo,hi=min(heights),max(heights)
        pad=max(.05,(hi-lo)*.1)
        lo-=pad
        hi+=pad
        def X(d):return LEFT+(RIGHT-LEFT)*d/run
        def Y(h):return BOTTOM-(BOTTOM-TOP)*(h-lo)/(hi-lo)
        if rows:
            t(14,164,"━  Live ground" if live else "━  Dump ground" if self.capture else "━  Saved ground",GREEN,12,bold=True,
              tip="Green is the measured ground elevation from the running game, debug dump, or save shown here.")
        t(146,164,"┄  Target (m)",AMBER,12,bold=True,tip=TARGET_TIP)
        p.tips.add(c.create_rectangle(LEFT,TOP,RIGHT,BOTTOM,fill="#162b36",outline=""),
                   "Move the pointer or scroll to inspect an elevation along the road.")
        for i in range(5):
            h=lo+(hi-lo)*i/4
            c.create_line(LEFT,Y(h),RIGHT,Y(h),fill="#2c4553")
            t(LEFT-5,Y(h),f"{h:.2f}",DIM,11,"e",tip="Game-world elevation in metres.")
        for i in range(4):
            t(X(run*i/3),324,f"{run*i/3:.1f} m",DIM,11,"center" if i!=3 else "e",
              tip="Horizontal distance along the profile from its start.")
        segment=[]
        for d,h,target in rows+[(0,None,0)]:
            if h is not None:
                segment.extend([X(d),Y(h)])
            else:
                if len(segment)>=4:
                    c.create_line(*segment,fill=GREEN,width=2)
                elif segment:
                    u,v=segment
                    c.create_oval(u-2,v-2,u+2,v+2,fill=GREEN)
                segment=[]
        for a,low_mark,b,high_mark in targets:
            c.create_line(X(a),Y(low_mark),X(b),Y(high_mark),fill=AMBER,dash=(6,4),width=2)
        if route:
            last=LEFT-30
            for (key,_),station in zip(route.stakes,route.stations):
                x=X(station)
                c.create_line(x,TOP,x,TOP+5,fill=AMBER)
                if last+30<=x<=RIGHT-30 or station==run:
                    t(x,TOP+13,f"#{key}",AMBER,10,"center",True,tip="This grade stake's position along the road.")
                    last=x
        if rows:
            self.draw_inspection(rows,valid,X,Y,stamp)
        else:
            t(204,365,self.message or "No captured ground along this line",AMBER,13,"center")
        location=(lambda distance:f"{distance:.1f} m from start") if route else lambda distance:road_location(distance,run)
        if dozer is not None:
            distance,offset=locate(dozer)
            ground=dozer[2]
            x,y=X(max(0,min(distance,run))),Y(ground)
            p.tips.add(c.create_polygon(x,y-7,x+7,y,x,y+7,x-7,y,fill=DOZER_COLOR,outline="#101a22",
                                        width=2,tags=("dozer",)),
                       "The vehicle sensor's elevation and position along the road.")
            if player is None:
                label=p.vehicle_readout
                t(13,487,f"{label.capitalize()} ground {ground:.2f} m  •  {location(distance)}  •  {offset:.1f} m off line",
                  DOZER_COLOR,12,bold=True,
                  tip="Sensor ground elevation, distance along the profile, and lateral distance to the centerline.")
        if player is not None:
            distance,offset=locate(player)
            x=X(max(0,min(distance,run)))
            y=BOTTOM+10
            p.tips.add(c.create_oval(x-6,y-6,x+6,y+6,fill=PLAYER_COLOR,outline="#101a22",width=2,tags=("road_player",)),
                       "Your position projected onto the road centerline.")
            t(13,487,f"● You  •  {location(distance)}  •  {offset:.1f} m off line",PLAYER_COLOR,13,bold=True,
              tip="Your distance along the profile and sideways distance from the road centerline.")

    def draw_inspection(self,rows,valid,X,Y,stamp):
        t,c=self.p.text,self.p.c
        d,h,target=rows[min(self.index,len(rows)-1)]
        x=X(d)
        c.create_line(x,TOP,x,BOTTOM,fill=LIGHT,dash=(2,2))
        for value,color in ((target,AMBER),(h,GREEN)):
            if value is not None:
                y=Y(value)
                c.create_oval(x-4,y-4,x+4,y+4,fill=color,outline="#101a22")
        c.create_rectangle(10,334,398,376,fill="#203541",outline="")
        t(19,345,f"At {d:.2f} m",LIGHT,14,bold=True,tip="Distance from the start to the sample under the inspection cursor.")
        delta=None if h is None or target is None else target-h
        action="No ground data" if delta is None else "On grade" if abs(delta)<.005 else ("Fill " if delta>0 else "Cut ")+f"{abs(delta):.2f} m"
        t(387,345,action,RED if delta is not None and delta<-.005 else LIGHT,15,"e",True,
          tip="Vertical difference at the selected point. Cut means remove dirt. Fill means add dirt.")
        t(19,365,"Ground —" if h is None else f"Ground {h:.2f} m",GREEN,
          tip="Measured ground elevation at the selected point. A dash means the source has no reading there.")
        t(387,365,f"Target {target:.2f} m" if target is not None else "Target —",AMBER,13,"e",tip=TARGET_TIP)
        if valid:
            t(13,389,f"Max fill {max(0,max(valid)):.2f} m    •    Max cut {max(0,-min(valid)):.2f} m",LIGHT,13,bold=True,
              tip="Tallest fill and deepest cut along the sampled centerline, measured vertically.")
        missing=len(rows)-len(valid)
        coverage=(f"{missing} missing samples • gaps left blank" if missing else
                  f"{len(rows)} samples   •   Hover or scroll to inspect")
        if not valid:
            coverage="No captured ground along this line"
        t(13,409,coverage,AMBER if missing else DIM,12,
          tip="Number of terrain readings along the line. Missing readings leave breaks in the ground trace.")
        if stamp is not None:
            date=datetime.fromtimestamp(stamp/1e9)
            t(397,409,date.strftime(("%H:%M:%S" if missing else "%d %b %H:%M:%S")),DIM,11,"e",
              tip="Local time of the live response or the terrain snapshot used for the graph.")

    def open_capture(self):
        path = filedialog.askopenfilename(
            parent=self.p.root, title="Open a Dirt Town dump from this site",
            initialdir=HOME, filetypes=[("Dirt Town dump", "*.zip *.overlay")])
        if path:
            self.capture=Path(path)
            self.retry()

    def use_save(self):
        self.capture=None
        self.retry()

    def retry(self):
        self.refresh(True)
        self.p.draw()
