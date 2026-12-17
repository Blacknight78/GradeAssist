"""Embedded terrain profile with read-only, asynchronous save sampling."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from tkinter import filedialog
import json
import math
import struct
from zipfile import BadZipFile
from terrain_scan import Ground
from live_profile import LiveProfile, PLUGIN
from survey import HOME, measure

GREEN="#74e3ac"
AMBER="#ffca64"
DIM="#bfd3de"
LIGHT="#eff7fc"
RED="#ff9881"
DOZER_COLOR="#69dcff"
LEFT,RIGHT,TOP,BOTTOM=57,388,192,344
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
    source,a,b=key
    path=source[0]
    ground=Ground(path) if path.suffix.lower()==".save" else Ground.from_capture(path)
    rows=list(ground.profile((*a,0),(*b,0)))
    if snapshot(source[0])!=source:
        raise ValueError("Save changed during scan")
    return [(d,h) for d,h,_ in rows]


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
        self.index=0
        self.message=""
        self.tick=0
        self.fresh=False
        self.capture=None
        self.last_capture=None
        self.live=LiveProfile()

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
            if self.context is None or self.context[0]!=p.token:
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
            if k in self.p.points and not self.p.excluded(k) and k not in self.pair and not self.fresh:
                self.pair=[k,None]
            self.refresh()
        self.p.draw()

    def refresh(self,force=False):
        p=self.p
        path=self.capture or p.state.save_path
        key=None
        reason="Select two different sticks"
        if None not in self.pair:
            a,b=(p.points[k] for k in self.pair)
            if measure(a,b)[2] is None:
                reason="Sticks share the same position"
            elif path is None:
                reason="Waiting for a local save"
            else:
                try:
                    key=(snapshot(path),a[:2],b[:2])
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
        self.message=reason if not key else "Reading terrain…"
        self.job=self.worker.submit(sample,key) if key else None

    def poll(self):
        if not self.active:
            return
        target=None
        if (not self.capture and not self.p.preview and not self.p.watch.closed
                and None not in self.pair and PLUGIN.is_file()):
            a,b=(self.p.points[k][:2] for k in self.pair)
            if a!=b:
                target=(self.context,a,b)
        if self.live.update(target):
            self.p.draw()
        self.tick+=1
        if self.tick%4==0:
            previous=self.key
            self.refresh()
            if previous!=self.key:
                self.p.draw()
        if self.job and self.job.done():
            try:
                self.data=self.job.result()
                self.index=len(self.data)//2
                self.message=""
            except (OSError,ValueError,struct.error,OverflowError,BadZipFile):
                self.message=("Cannot read terrain from this dump" if self.capture else
                              "Cannot read terrain • save again and retry")
            self.job=None
            self.p.draw()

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

    def draw(self):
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
        t(146,164,"┄  Target",AMBER,12,bold=True)
        t(394,164,"Elevation (m)",DIM,11,"e")
        c.create_rectangle(LEFT,TOP,RIGHT,BOTTOM,fill="#162b36",outline="")
        for i in range(5):
            h=lo+(hi-lo)*i/4
            c.create_line(LEFT,Y(h),RIGHT,Y(h),fill="#2c4553")
            t(LEFT-5,Y(h),f"{h:.2f}",DIM,11,"e")
        for i in range(4):
            t(X(run*i/3),359,f"{run*i/3:.1f} m",DIM,11,"center" if i!=3 else "e")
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
            self.draw_inspection(rows,valid,X,Y,live_rows,490 if position is not None else 480)
        else:
            t(204,406,self.message or "No captured ground along this line",AMBER,13,"center")
        if position is not None:
            distance,offset,ground=position
            x,y=X(max(0,min(distance,run))),Y(ground)
            c.create_polygon(x,y-7,x+7,y,x,y+7,x-7,y,fill=DOZER_COLOR,outline="#101a22",
                             width=2,tags=("dozer",))
            label=p.vehicle_label
            t(224,164,f"◆  Live {label}",DOZER_COLOR,12,bold=True)
            if distance<0:
                location=f"{-distance:.1f} m before A"
            elif distance>run:
                location=f"{distance-run:.1f} m past B"
            else:
                location=f"{distance:.1f} m from A"
            t(13,470,f"{label.capitalize()} ground {ground:.2f} m  •  {location}  •  {offset:.1f} m off line",
              DOZER_COLOR,12,bold=True)

    def draw_inspection(self,rows,valid,X,Y,live_rows,footer_y):
        t,c=self.p.text,self.p.c
        d,h,target=rows[min(self.index,len(rows)-1)]
        x=X(d)
        c.create_line(x,TOP,x,BOTTOM,fill=LIGHT,dash=(2,2))
        for value,color in ((target,AMBER),(h,GREEN)):
            if value is not None:
                y=Y(value)
                c.create_oval(x-4,y-4,x+4,y+4,fill=color,outline="#101a22")
        c.create_rectangle(10,377,398,436,fill="#203541",outline="")
        t(19,393,f"At {d:.2f} m",LIGHT,14,bold=True)
        delta=None if h is None else target-h
        action="No ground data" if delta is None else "On grade" if abs(delta)<.005 else ("Fill " if delta>0 else "Cut ")+f"{abs(delta):.2f} m"
        t(387,393,action,RED if delta is not None and delta<-.005 else LIGHT,15,"e",True)
        t(19,418,"Ground —" if h is None else f"Ground {h:.2f} m",GREEN)
        t(387,418,f"Target {target:.2f} m",AMBER,13,"e")
        if valid:
            t(13,450,f"Max fill {max(0,max(valid)):.2f} m    •    Max cut {max(0,-min(valid)):.2f} m",LIGHT,13,bold=True)
        missing=len(rows)-len(valid)
        coverage=(f"{missing} missing samples • gaps left blank" if missing else
                  f"{len(rows)} samples   •   Hover or scroll to inspect")
        if not valid:
            coverage="No captured ground along this line"
        t(13,footer_y,coverage,AMBER if missing else DIM,12)
        stamp=datetime.fromtimestamp((self.live.stamp if live_rows else self.key[0][1])/1e9)
        t(397,footer_y,stamp.strftime(("%H:%M:%S" if missing else "%d %b %H:%M:%S")),DIM,11,"e")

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
