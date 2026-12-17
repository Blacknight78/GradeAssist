"""Embedded terrain profile with read-only, asynchronous save sampling."""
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
from live_profile import LiveEarthwork, LiveProfile
from live_setup import current_game, plugin_path
from pad import build_pad, sample_grid
from survey import HOME, measure

GREEN="#74e3ac"
AMBER="#ffca64"
DIM="#bfd3de"
LIGHT="#eff7fc"
RED="#ff9881"
DOZER_COLOR="#69dcff"
FILL="#82baff"
PAD_MAP=(12,148,396,372)
LEFT,RIGHT,TOP,BOTTOM=57,388,185,305
SELECTION_FILE=HOME/"grade-assist-selection.json"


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


def pad_action(delta):
    if delta is None:
        return "No ground data",DIM
    if abs(delta)<.005:
        return "On grade",GREEN
    action,color=("Fill",FILL) if delta>0 else ("Cut",RED)
    return f"{action} {abs(delta):.2f} m",color


def dozer_position(a,b,run,dozer):
    dx,dz=(b[0]-a[0])/run,(b[1]-a[1])/run
    x,z,ground=dozer
    x,z=x-a[0],z-a[1]
    return x*dx+z*dz,abs(x*dz-z*dx),ground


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

    @property
    def is_pad(self):
        state=self.p.state
        return state.groups[state.area][0]=="Pad"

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
            if not self.is_pad and k in self.p.points and not self.p.excluded(k) and k not in self.pair and not self.fresh:
                self.pair=[k,None]
            self.refresh()
        self.p.draw()

    def refresh(self,force=False):
        p=self.p
        path=self.capture or p.state.save_path
        key=None
        self.pad=None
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
            return
        target=None
        area_target=self.area_target()
        if area_target and not self.is_pad:
            a,b=(self.p.points[k][:2] for k in self.pair)
            target=(self.context,a,b)
        line_changed=self.live.update(target)
        area_changed=self.live_earthwork.update(area_target)
        if area_changed and self.pad_cursor is not None:
            point=self.pad_cursor[:2]
            self.pad_cursor=next((row for row in self.pad_rows if row[:2]==point),None)
        if line_changed or area_changed:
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

    def area_target(self):
        p=self.p
        if not self.active or self.capture or p.preview or p.watch.closed or not plugin_path(self.live_game).is_file():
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
        self.fresh=False
        self.pair[self.picker]=k
        self.picker=None
        if None not in self.pair:
            self.remember()
        self.refresh()
        self.p.draw()

    def swap(self):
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

    def change_page(self,d):
        self.page+=d
        self.p.draw()

    def inspect(self,x=None,step=0):
        rows=self.live.rows or self.data
        if not rows or self.picker is not None:
            return
        n=len(rows)-1
        if x is None:
            i=self.index+step
        else:
            d=(x-LEFT)/(RIGHT-LEFT)*rows[-1][0]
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
            t(13,y,self.message or "Waiting for terrain",DIM,12)
            return
        if volume.readings:
            t(13,y,f"Est. cut {volume.cut:,.2f} m³",RED,13,bold=True)
            t(395,y,f"Est. fill {volume.fill:,.2f} m³",FILL,13,"e",True)
        else:
            t(13,y,"No ground data for cut and fill",DIM,13)
        source="Live" if live is not None else "Dump" if self.capture else "Save"
        percent=100*volume.covered/volume.area
        percent_label="<100%" if 99.95<=percent<99.999999 else f"{percent:.1f}%"
        area=f"{volume.covered:,.1f}/{volume.area:,.1f} m²"
        coverage_color=AMBER if percent<99.999999 else DIM
        t(13,y+20,f"{source}  •  {area} sampled ({percent_label})",coverage_color,12)

    def draw_pad(self):
        p=self.p
        t,btn,c=p.text,p.button,p.c
        btn(139,509,128,"Open debug dump",self.open_capture)
        if self.capture:
            btn(306,509,89,"Use save",self.use_save)
        elif self.pad:
            btn(306,509,89,"Rescan",self.retry)
        if self.pad is None:
            t(204,214,self.message or "Choose a pad group",LIGHT,16,"center",True)
            t(204,252,"Use the same group for all the corners.",DIM,13,"center")
            return
        pad=self.pad
        t(13,100,f"{pad.area:,.1f} m²   •   {len(pad.stakes)} stakes",LIGHT,15,bold=True)
        marks=[point[2] for _,point in pad.stakes]
        low,high=min(marks),max(marks)
        target=f"Target {low:.2f} m" if high-low<.005 else f"Est. target {low:.2f}–{high:.2f} m"
        t(395,100,target,AMBER,12,"e",True)
        t(13,127,"● Cut",RED,13,bold=True)
        t(78,127,"● Fill",FILL,13,bold=True)
        t(143,127,"● On grade",GREEN,13,bold=True)
        t(395,127,"+X →   +Z ↓",DIM,12,"e")
        c.create_rectangle(*PAD_MAP,fill="#162b36",outline="")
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
            c.create_oval(u-4,v-4,u+4,v+4,fill=LIGHT,outline="#101a22")
            t(u,v-12,f"#{k}",LIGHT,11,"center",True)
        if self.pad_cursor is not None:
            x,z,ground,target=self.pad_cursor
            u,v=xy(x,z)
            c.create_oval(u-6,v-6,u+6,v+6,outline=LIGHT,width=2)
            action,color=pad_action(None if ground is None else target-ground)
            t(13,395,action,color,14,bold=True)
            t(395,395,f"Target {target:.2f} m",AMBER,13,"e")
        elif valid:
            t(13,395,f"Max cut {max(0,-min(valid)):.2f} m     Max fill {max(0,max(valid)):.2f} m",LIGHT,14,bold=True)
        self.draw_volume(418)
        shallow,steep=pad.slope
        if low==high:
            slope="Target slope 0.00%"
        elif f"{shallow:.2f}"==f"{steep:.2f}":
            slope=f"Est. target slope {steep:.2f}%"
        else:
            slope=f"Est. target slopes {shallow:.2f}–{steep:.2f}%"
        t(13,483,slope,AMBER,12)
        if p.dozer is not None:
            x,z,ground=p.dozer
            target=pad.target(x,z)
            action="Outside pad"
            u,v=xy(x,z)
            left,top,right,bottom=PAD_MAP
            if left+7<=u<=right-7 and top+7<=v<=bottom-7:
                c.create_polygon(u,v-7,u+7,v,u,v+7,u-7,v,fill=DOZER_COLOR,outline="#101a22",
                                 width=2,tags=("pad_vehicle",))
            if target is not None:
                action=pad_action(target-ground)[0]
            label=p.vehicle_label
            t(13,458,f"◆ Live {label}  {ground:.2f} m",DOZER_COLOR,13,bold=True)
            t(395,458,action,DOZER_COLOR,13,"e",True)

    def draw(self):
        if self.is_pad:
            self.draw_pad()
            return
        p=self.p
        t,btn,c=p.text,p.button,p.c
        for i,k in enumerate(self.pair):
            label=("A" if i==0 else "B")+"   "+(f"#{k}" if k else "Pick stick")+"   ▾"
            btn(12+220*i,84,163,label,lambda n=i:self.choose(n),AMBER if self.picker==i else LIGHT)
        if None not in self.pair:
            btn(183,84,41,"⇄",self.swap)
        if self.picker is not None:
            ids=[k for k in sorted(p.points) if not p.excluded(k) and k!=self.pair[1-self.picker]]
            self.page=max(0,min(self.page,(len(ids)-1)//24))
            start=self.page*24
            t(14,139,"Choose an enabled stick" if ids else "No other enabled sticks in this group",DIM)
            for i,k in enumerate(ids[start:start+24]):
                btn(12+i%4*97,162+i//4*42,90,f"#{k}",lambda key=k:self.pick(key))
            if start:
                btn(12,430,85,"Previous",lambda:self.change_page(-1))
            if start+24<len(ids):
                btn(310,430,85,"Next",lambda:self.change_page(1))
            btn(156,430,94,"Cancel",lambda:self.choose(self.picker))
            return
        btn(12,509,98,"New pair",self.clear)
        btn(139,509,128,"Open debug dump",self.open_capture)
        if self.capture:
            btn(306,509,89,"Use save",self.use_save)
        btn(248,151,148,f"Width {self.road_width:g} m",self.edit_road_width)
        if None in self.pair:
            t(204,214,"Choose two grade sticks",LIGHT,18,"center",True)
            t(204,253,"Enter height mode on each stick in the game",DIM,13,"center")
            t(204,276,"or use the A and B buttons above.",DIM,13,"center")
            t(204,321,"Both sticks must be in the same group.",DIM,12,"center")
            return
        a,b=(p.points[k] for k in self.pair)
        run,rise,grade=measure(a,b)
        if not self.capture:
            btn(306,509,89,"Rescan",self.retry)
        if grade is None:
            t(204,260,"Sticks share the same position",AMBER,14,"center")
            return
        t(14,132,f"{run:.2f} m   /   {grade:+.2f}% grade",LIGHT,15,bold=True)
        t(393,132,f"Rise {rise:+.2f} m",DIM,13,"e")
        self.draw_volume(440)
        live_rows=self.live.rows if self.live.target and self.live.target[1:]==(a[:2],b[:2]) and not self.capture else []
        profile=live_rows or self.data
        dozer=p.dozer
        position=dozer_position(a,b,run,dozer) if dozer is not None else None
        if not profile and position is None:
            if self.message:
                t(204,260,self.message,AMBER,14,"center")
            return
        rows=[(d,h,a[2]+rise*d/run) for d,h in profile]
        valid=[target-h for d,h,target in rows if h is not None]
        heights=[a[2],b[2]]+[v for d,h,target in rows for v in (h,target) if v is not None]
        if position is not None:
            heights.append(position[2])
        lo,hi=min(heights),max(heights)
        pad=max(.05,(hi-lo)*.1)
        lo-=pad
        hi+=pad
        def X(d):return LEFT+(RIGHT-LEFT)*d/run
        def Y(h):return BOTTOM-(BOTTOM-TOP)*(h-lo)/(hi-lo)
        if profile:
            t(14,164,"━  Live ground" if live_rows else "━  Dump ground" if self.capture else "━  Saved ground",GREEN,12,bold=True)
        t(146,164,"┄  Target (m)",AMBER,12,bold=True)
        c.create_rectangle(LEFT,TOP,RIGHT,BOTTOM,fill="#162b36",outline="")
        for i in range(5):
            h=lo+(hi-lo)*i/4
            c.create_line(LEFT,Y(h),RIGHT,Y(h),fill="#2c4553")
            t(LEFT-5,Y(h),f"{h:.2f}",DIM,11,"e")
        for i in range(4):
            t(X(run*i/3),320,f"{run*i/3:.1f} m",DIM,11,"center" if i!=3 else "e")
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
        c.create_line(LEFT,Y(a[2]),RIGHT,Y(b[2]),fill=AMBER,dash=(6,4),width=2)
        if profile:
            self.draw_inspection(rows,valid,X,Y,live_rows)
        else:
            t(204,365,"No captured ground along this line",AMBER,13,"center")
        if position is not None:
            distance,offset,ground=position
            x,y=X(max(0,min(distance,run))),Y(ground)
            c.create_polygon(x,y-7,x+7,y,x,y+7,x-7,y,fill=DOZER_COLOR,outline="#101a22",
                             width=2,tags=("dozer",))
            label=p.vehicle_label
            if distance<0:
                location=f"{-distance:.1f} m before A"
            elif distance>run:
                location=f"{distance-run:.1f} m past B"
            else:
                location=f"{distance:.1f} m from A"
            t(13,487,f"{label.capitalize()} ground {ground:.2f} m  •  {location}  •  {offset:.1f} m off line",
              DOZER_COLOR,12,bold=True)

    def draw_inspection(self,rows,valid,X,Y,live_rows):
        t,c=self.p.text,self.p.c
        d,h,target=rows[min(self.index,len(rows)-1)]
        x=X(d)
        c.create_line(x,TOP,x,BOTTOM,fill=LIGHT,dash=(2,2))
        for value,color in ((target,AMBER),(h,GREEN)):
            if value is not None:
                y=Y(value)
                c.create_oval(x-4,y-4,x+4,y+4,fill=color,outline="#101a22")
        c.create_rectangle(10,334,398,376,fill="#203541",outline="")
        t(19,345,f"At {d:.2f} m",LIGHT,14,bold=True)
        delta=None if h is None else target-h
        action="No ground data" if delta is None else "On grade" if abs(delta)<.005 else ("Fill " if delta>0 else "Cut ")+f"{abs(delta):.2f} m"
        t(387,345,action,RED if delta is not None and delta<-.005 else LIGHT,15,"e",True)
        t(19,365,"Ground —" if h is None else f"Ground {h:.2f} m",GREEN)
        t(387,365,f"Target {target:.2f} m",AMBER,13,"e")
        if valid:
            t(13,389,f"Max fill {max(0,max(valid)):.2f} m    •    Max cut {max(0,-min(valid)):.2f} m",LIGHT,13,bold=True)
        missing=len(rows)-len(valid)
        coverage=(f"{missing} missing samples • gaps left blank" if missing else
                  f"{len(rows)} samples   •   Hover or scroll to inspect")
        if not valid:
            coverage="No captured ground along this line"
        t(13,409,coverage,AMBER if missing else DIM,12)
        stamp=datetime.fromtimestamp((self.live.stamp if live_rows else self.key[0][1])/1e9)
        t(397,409,stamp.strftime(("%H:%M:%S" if missing else "%d %b %H:%M:%S")),DIM,11,"e")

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
