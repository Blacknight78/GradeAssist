"""Grade Assist. All navigation and exclusions are local to the panel."""
import json
import math
import time
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox
from heapq import nsmallest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from zipfile import BadZipFile
from survey import Survey, Watch, HOME, measure
from terrain_view import TerrainView, DOZER_COLOR, TOP, BOTTOM
from topography import Topography
from tooltips import CanvasTooltips
from auto_start import PANEL_TITLE
import live_setup
import loader_update
import app_update

W=408
H=546
BG="#101a22"
WHITE="#ffffff"
DIM="#bfd3de"
GOLD="#ffbf52"
CYAN="#41dafa"
OFF="#637782"
MAP=(8,79,W-8,322)
DOZER_INSET=(22,113,W-22,293)
MESH_INSET=(MAP[0],115,MAP[2],293)
TEXT_SIZES=(100,125,150,175,200)
DEFAULT_TEXT_SIZE=150
DISPLAY_SETTINGS=HOME/"grade-assist-display.json"


def neighbours(points,key):
    # Same consecutive-ID convention as the segment reader. Never bridge exclusions.
    ids=sorted(points)
    if key not in points:
        return []
    i=ids.index(key)
    return [(ids[j],color) for j,color in [(i-1,CYAN),(i+1,GOLD)] if 0<=j<len(ids)]


def project(point,center,yaw,tilt,scale):
    dx,dz,dy=(a-b for a,b in zip(point,center))
    across=dx*math.cos(yaw)-dz*math.sin(yaw)
    depth=dx*math.sin(yaw)+dz*math.cos(yaw)
    return (W/2+scale*across,205+scale*(depth*math.sin(tilt)-dy*math.cos(tilt)))


def map_position(point,center,yaw,tilt,scale):
    # Grade marks and dozer ground heights use different vertical references.
    return project((*point[:2],center[2]),center,yaw,tilt,scale)


def clip(a,b,bounds=MAP):
    # Trim projected segments to the inset without drawing through the controls.
    lo,hi=0.,1.
    for i in (0,1):
        d=b[i]-a[i]
        if abs(d)<1e-8:
            if not bounds[i]<=a[i]<=bounds[i+2]:
                return None
        else:
            u,v=sorted(((bounds[i]-a[i])/d,(bounds[i+2]-a[i])/d))
            lo=max(lo,u)
            hi=min(hi,v)
    if hi<=lo:
        return None
    return tuple(a[i]+t*(b[i]-a[i]) for t in (lo,hi) for i in (0,1))


def clip_face(points):
    for axis,edge,sign in ((0,MESH_INSET[0],1),(1,MESH_INSET[1],1),
                           (0,MESH_INSET[2],-1),(1,MESH_INSET[3],-1)):
        if not points:
            break
        clipped=[]
        for a,b in zip(points[-1:]+points[:-1],points):
            inside_a=sign*(a[axis]-edge)>=0
            inside_b=sign*(b[axis]-edge)>=0
            if inside_a!=inside_b:
                ratio=(edge-a[axis])/(b[axis]-a[axis])
                clipped.append(tuple(x+ratio*(y-x) for x,y in zip(a,b)))
            if inside_b:
                clipped.append(b)
        points=clipped
    return points


def mesh_color(face,low,high):
    a,b,c=face
    ux,uz,uh=(q-p for p,q in zip(a,b))
    vx,vz,vh=(q-p for p,q in zip(a,c))
    normal=(uz*vh-uh*vz,uh*vx-ux*vh,ux*vz-uz*vx)
    light=sum(n*l for n,l in zip(normal,(-.45,-.35,.82)))/math.hypot(*normal)
    relief=(sum(point[2] for point in face)/3-low)/max(.4,high-low)
    brightness=.42+.42*max(0,light)+.16*relief
    rgb=(75+76*relief,124+57*relief,109+36*relief)
    return "#"+"".join(f"{round(channel*brightness):02x}" for channel in rgb)


class Panel:
    def __init__(self,root):
        self.root=root
        root.title(PANEL_TITLE)
        root.overrideredirect(True)
        root.attributes("-topmost",True)
        self.text_sizes=tuple(size for size in TEXT_SIZES if
                              W*size/100<=root.winfo_screenwidth()-20 and
                              H*size/100<=root.winfo_screenheight()-20) or (100,)
        try:
            display_settings=json.loads(DISPLAY_SETTINGS.read_text(encoding="utf-8"))
            preferred=display_settings.get("text_size",DEFAULT_TEXT_SIZE)
            if preferred not in TEXT_SIZES:
                preferred=DEFAULT_TEXT_SIZE
            tooltips=display_settings.get("tooltips",True) is not False
        except (OSError,ValueError,TypeError,AttributeError):
            preferred=DEFAULT_TEXT_SIZE
            tooltips=True
        self.text_size=max(size for size in self.text_sizes if size<=preferred)
        self.display_open=False
        self.display_error=False
        self.live_setup_open=False
        self.app_updates_open=False
        self.app_release=None
        self.app_check=None
        self.app_update_status=""
        self.live_game=live_setup.current_game()
        self.loader_check=None
        self.network_worker=ThreadPoolExecutor(max_workers=2)
        self.follow_dozer=False
        self.terrain_layer=None
        self.topography=Topography()
        left=max(0,root.winfo_screenwidth()-self.pixels(W)-30)
        self.place(left,75,self.pixels(H))
        self.c=tk.Canvas(root,width=W,height=H,bg=BG,highlightthickness=0)
        self.c.pack()
        self.tips=CanvasTooltips(self.c,self.pixels,enabled=tooltips)
        self.watch=Watch()
        self.terrain=TerrainView(self)
        self.preview=None
        self.fold=False
        self.drag=None
        self.disabled=set()
        self.selected=self.target=self.last_game=None
        self.yaw=0.
        self.tilt=math.radians(54)
        self.scale=1.
        self.center=(0.,0.,0.)
        self.animation=None
        self.hot=[]
        self.c.bind("<ButtonPress-1>",self.press)
        self.c.bind("<B1-Motion>",self.move)
        self.c.bind("<ButtonRelease-1>",lambda e:setattr(self,"drag",None))
        self.c.bind("<MouseWheel>",self.wheel)
        self.c.bind("<Motion>",self.hover)
        self.c.bind("<Leave>",self.tips.clear)
        root.bind("<Escape>",lambda e: root.destroy())
        self.poll(True)

    @property
    def state(self):
        return self.preview or self.watch.survey

    @property
    def points(self):
        return self.state.groups[self.state.area][1]

    @property
    def dozer(self):
        return self.state.tracked_vehicle[1] if not self.preview and not self.watch.closed else None

    @property
    def vehicle_label(self):
        key,position=self.state.tracked_vehicle
        if key and key[0]=="gradeassist_crawler":
            return "Crawler"
        if position is not None and (key is None or key[0]=="gradeassist_cat_d8"):
            return "D8"
        return "vehicle"

    @property
    def vehicle_readout(self):
        key,_=self.state.tracked_vehicle
        version=self.watch.mod_versions.get(key[0]) if key else None
        return f"{self.vehicle_label} v{version}" if version is not None else self.vehicle_label

    def poll(self,first=False):
        old=self.watch.identity
        try:
            changed=self.watch.poll()
        except OSError:
            changed=False
        if first and not self.watch.survey.site and not self.watch.branch:
            self.open_preview()
        if changed and not first and (old!=self.watch.identity or self.watch.survey.site):
            self.preview=None
        if changed or first:
            s=self.state
            token=(self.watch.identity,id(s),s.site,id(s.groups))
            if token!=getattr(self,"token",None):
                self.disabled.clear()
                self.last_game=None
                self.token=token
            if s.focus in self.points:
                self.last_game=(s.area,s.focus)
            key=s.focus if s.focus in self.points else self.selected
            if key not in self.points:
                key=next(iter(self.points),None)
            new_selection=s.selection_event!=getattr(self,"last_selection",None)
            self.last_selection=s.selection_event
            self.terrain.sync()
            if not first and not new_selection and self.target in self.points and getattr(self,"area",None)==s.area and self.game_focus==s.focus and self.selected in self.points:
                if self.animation is None and not self.follow_dozer:
                    self.center=self.points[self.target]
                self.draw()
            else:
                self.select(key)
            self.game_focus=s.focus
        self.terrain.poll()
        if (self.terrain_layer and not (self.terrain.active or self.fold or self.display_open)
                and self.topography.job and self.topography.job.done()):
            self.draw()
        self.root.after(250,self.poll)

    def open_preview(self):
        for p in HOME.glob("*/saves/valley.save"):
            self.preview=Survey()
            self.preview.load(p)
            break

    def excluded(self,k):
        return (bool(self.preview),self.state.site,self.state.area,k) in self.disabled

    def toggle(self,k):
        self.disabled.symmetric_difference_update({(bool(self.preview),self.state.site,self.state.area,k)})
        if self.excluded(k) and self.target==k:
            self.aim(self.selected,True)
        self.draw()

    def select(self,k):
        self.area=self.state.area
        self.selected=k
        self.aim(k,True,False)

    def aim(self,k,fit=False,animate=True):
        self.target=k
        if self.animation is not None:
            self.root.after_cancel(self.animation)
            self.animation=None
        if self.follow_dozer or k not in self.points:
            self.draw()
            return
        dest=self.points[k]
        fit_points=[self.points[j] for j,_ in neighbours(self.points,k)]
        if fit and self.dozer is not None:
            fit_points.append(self.dozer)
        radius=max([math.dist(dest[:2],point[:2]) for point in fit_points]+[.4])
        scale=min(120.,82/radius) if fit else min(160.,max(1.7*self.scale,1.))
        start=time.monotonic()
        old=self.center
        initial=self.scale
        def frame():
            f=min(1.,(time.monotonic()-start)/.35) if animate else 1.
            t=f*f*(3-2*f)
            self.center=tuple(a+(b-a)*t for a,b in zip(old,dest))
            self.scale=initial+(scale-initial)*t
            self.draw()
            self.animation=self.root.after(16,frame) if f<1 else None
        frame()

    def group(self,step):
        self.state.area=(self.state.area+step)%8
        self.state.focus=None
        self.terrain.sync()
        self.select(next(iter(self.points),None))

    def back(self):
        if self.last_game:
            area,k=self.last_game
            if k in self.state.groups[area][1]:
                self.state.area=area
                self.terrain.sync()
                self.select(k)

    def toggle_follow(self):
        self.follow_dozer=not self.follow_dozer
        self.aim(self.selected,True,False)

    def toggle_topography(self,layer):
        self.terrain_layer=None if self.terrain_layer==layer else layer
        self.draw()

    def frame_dozer(self,dozer):
        def distance(key):
            return math.dist(self.points[key][:2],dozer[:2]),key

        stakes=nsmallest(3,(key for key in self.points if not self.excluded(key)),key=distance)
        positions=[dozer]+[self.points[key] for key in stakes]
        self.center=tuple((min(axis)+max(axis))/2 for axis in zip(*positions))
        projected=[map_position(point,self.center,self.yaw,self.tilt,1) for point in positions]
        horizontal=max(abs(x-W/2) for x,_ in projected)
        vertical=max(abs(y-205) for _,y in projected)
        # Leave space for the raised stake labels and the inset controls.
        self.scale=min(6.,150/max(horizontal,1),52/max(vertical,1))
        return stakes

    def pixels(self,value):
        return round(value*self.text_size/100)

    def place(self,left,top,height):
        left=max(0,min(self.root.winfo_screenwidth()-self.pixels(W),left))
        top=max(0,min(self.root.winfo_screenheight()-height,top))
        self.root.geometry(f"+{left}+{top}")

    def display(self):
        self.display_open=not self.display_open
        self.live_setup_open=False
        self.app_updates_open=False
        if self.fold:
            self.fold=False
            self.place(self.root.winfo_x(),self.root.winfo_y(),self.pixels(H))
        self.draw()

    def live_setup_view(self):
        self.live_setup_open=not self.live_setup_open
        self.draw()

    def show_app_updates(self):
        self.display_open=True
        self.app_updates_open=True
        self.live_setup_open=False
        if self.fold:
            self.fold_panel()
        else:
            self.draw()

    def check_app_updates(self):
        if self.app_check is not None:
            return
        self.app_update_status="Checking GitHub…"
        self.app_check=self.network_worker.submit(app_update.check)
        self.draw()

        def finish():
            if not self.app_check.done():
                self.root.after(125,finish)
                return
            try:
                self.app_release=self.app_check.result()
            except (OSError,ValueError,TypeError,KeyError):
                self.app_update_status="Could not check GitHub. Try again."
            else:
                self.app_update_status=(f"Available {self.app_release.removeprefix('v')}"
                                        if self.app_release else "You have the newest available build.")
            finally:
                self.app_check=None
                self.draw()
        self.root.after(125,finish)

    def open_app_release(self):
        if self.app_release:
            webbrowser.open(app_update.PAGE+self.app_release)

    def choose_game_folder(self):
        selected=filedialog.askdirectory(parent=self.root,title="Dirt Town game folder",
                                         initialdir=self.live_game,mustexist=True)
        if selected:
            self.live_game=Path(selected)
            self.draw()

    def configure_live(self,enable):
        try:
            live_setup.remember_game(self.live_game)
            self.terrain.live_game=self.live_game
            try:
                live_setup.configure(self.live_game,enable)
            except PermissionError:
                live_setup.elevated_setup(self.live_game,enable)
                self.root.after(1500,self.draw)
                return
        except (OSError,ValueError,TypeError,KeyError) as error:
            messagebox.showerror("Live Terrain",str(error),parent=self.root)
        else:
            messagebox.showinfo("Live Terrain",
                                "Start Dirt Town and use the updated crawler dozer." if enable
                                else "Live Terrain setup disabled.",parent=self.root)
        self.draw()

    def toggle_loader_updates(self):
        try:
            enabled=not loader_update.automatic()
            loader_update.set_automatic(enabled)
            if enabled:
                loader_update.STATUS.unlink(missing_ok=True)
        except OSError as error:
            messagebox.showerror("Live Terrain",str(error),parent=self.root)
        self.draw()

    def check_loader(self):
        if self.loader_check is not None:
            return
        game=self.live_game
        self.loader_check=self.network_worker.submit(loader_update.update_loader,game)
        self.draw()

        def finish():
            if not self.loader_check.done():
                self.root.after(125,finish)
                return
            try:
                loader_update.report(self.loader_check.result())
            except PermissionError:
                try:
                    live_setup.elevated_setup(game,True,update=True)
                except (OSError,ValueError) as error:
                    messagebox.showerror("Live Terrain",str(error),parent=self.root)
            except (OSError,ValueError,TypeError,KeyError,BadZipFile) as error:
                message=str(error) if isinstance(error,live_setup.SetupError) else "Loader check unavailable. Try again."
                loader_update.report(message)
            finally:
                self.loader_check=None
                self.draw()
        self.root.after(125,finish)

    def set_text_size(self,size):
        self.text_size=size
        self.tips.clear()
        self.save_display_settings()
        self.place(self.root.winfo_x(),self.root.winfo_y(),self.pixels(H))
        self.draw()

    def toggle_tooltips(self):
        self.tips.enabled=not self.tips.enabled
        self.tips.clear()
        self.save_display_settings()
        self.draw()

    def save_display_settings(self):
        try:
            path=DISPLAY_SETTINGS.with_suffix(".tmp")
            path.write_text(json.dumps({"text_size":self.text_size,"tooltips":self.tips.enabled}),encoding="utf-8")
            path.replace(DISPLAY_SETTINGS)
        except OSError:
            self.display_error=True
        else:
            self.display_error=False

    def press(self,e):
        self.tips.clear()
        x,y=e.x*100/self.text_size,e.y*100/self.text_size
        for left,top,right,bottom,fn in reversed(self.hot):
            if left<=x<=right and top<=y<=bottom:
                fn()
                return
        if y<40:
            self.drag=("bar",e.x,e.y)
        elif self.display_open or self.fold:
            return
        elif self.terrain.active:
            self.hover(e)
        elif 79<y<322:
            self.drag=("orbit",x,y)

    def move(self,e):
        if not self.drag:
            self.hover(e)
            return
        kind,x,y=self.drag
        if kind=="bar":
            self.place(e.x_root-x,e.y_root-y,self.pixels(40 if self.fold else H))
        else:
            new_x,new_y=e.x*100/self.text_size,e.y*100/self.text_size
            self.yaw+=(new_x-x)*.012
            self.tilt=min(math.pi/2,max(.12,self.tilt+(new_y-y)*.008))
            self.drag=(kind,new_x,new_y)
            self.draw()

    def hover(self,e):
        if not (self.display_open or self.fold) and self.terrain.active:
            x,y=e.x*100/self.text_size,e.y*100/self.text_size
            if self.terrain.is_pad:
                self.terrain.inspect_pad(x,y)
            elif TOP<=y<=BOTTOM+15:
                self.terrain.inspect(x)
        self.tips.motion(e.x,e.y)

    def wheel(self,e):
        self.tips.clear()
        if self.display_open or self.fold:
            return
        if self.terrain.active:
            if not self.terrain.is_pad:
                self.terrain.inspect(step=1 if e.delta>0 else -1)
            return
        if not self.follow_dozer and 79<=e.y*100/self.text_size<=322:
            self.scale=max(.002,min(180.,self.scale*(1.22 if e.delta>0 else 1/1.22)))
            self.draw()

    def text(self,x,y,label,color=WHITE,size=13,anchor="w",bold=False,*,tip=None):
        item=self.c.create_text(x,y,text=label,fill=color,anchor=anchor,
                                font=("Segoe UI",-self.pixels(size),"bold" if bold else "normal"))
        self.tips.add(item,tip)

    def button(self,x,y,w,label,fn,color=WHITE,*,tip=None):
        item=self.c.create_rectangle(x,y,x+w,y+26,fill="#253947",outline="")
        self.tips.add(item,tip)
        self.text(x+w/2,y+13,label,color,12,"center",True)
        self.hot.append((x,y,x+w,y+26,fn))

    def draw_dozer(self,position):
        x,y=position
        left,top,right,bottom=DOZER_INSET
        if left<=x<=right and top<=y<=bottom:
            self.tips.add(self.c.create_polygon(x,y-7,x+7,y,x,y+7,x-7,y,fill=DOZER_COLOR,outline=BG,
                                                width=2,tags=("stick_dozer",)),
                          "Live ground-sensor position of the tracked vehicle.")
            self.text(192,98,f"◆  Live {self.vehicle_readout}",DOZER_COLOR,12,"center",True,
                      tip="Tracked vehicle and the version Dirt Town loaded.")
            return
        center=(W/2,205)
        _,_,edge_x,edge_y=clip(center,position,DOZER_INSET)
        distance=math.dist(center,position)
        dx,dy=(x-center[0])/distance,(y-center[1])/distance
        base_x,base_y=edge_x-13*dx,edge_y-13*dy
        self.c.create_polygon(edge_x,edge_y,base_x+6*dy,base_y-6*dx,base_x-6*dy,base_y+6*dx,
                              fill=DOZER_COLOR,outline=BG,width=2,tags=("stick_dozer_edge",))
        self.text(192,98,f"{self.vehicle_label.capitalize()} off view",DOZER_COLOR,12,"center",True,
                  tip="The vehicle is beyond the map edge. The diamond points toward it.")

    def draw_mesh(self,terrain,center,scale):
        yaw_sin,yaw_cos=math.sin(self.yaw),math.cos(self.yaw)
        tilt_sin,tilt_cos=math.sin(self.tilt),math.cos(self.tilt)
        def depth(face):
            return sum((x*yaw_sin+z*yaw_cos)*tilt_cos+h*tilt_sin for x,z,h in face)

        for face in sorted(terrain.faces,key=depth):
            points=[project(vertex,center,self.yaw,self.tilt,scale) for vertex in face]
            visible=clip_face(points)
            if len(visible)>=3:
                self.c.create_polygon(*visible,fill=mesh_color(face,terrain.low,terrain.high),
                                      outline="#49675d",tags=("terrain_mesh",))

    def scene(self,links):
        c=self.c
        self.tips.add(c.create_rectangle(*MAP,fill="#142731",outline=""),
                      "Drag to rotate. Scroll to zoom. Click a numbered stake to center it.")
        dozer=self.dozer
        tracking=self.follow_dozer and dozer is not None
        if tracking:
            stakes=self.frame_dozer(dozer)
        else:
            stakes=[self.selected]+[key for key,_ in links]
        follow_label="Following" if self.follow_dozer else "Follow"
        self.button(246,87,98,f"{follow_label} {self.vehicle_label}",
                    self.toggle_follow,DOZER_COLOR if self.follow_dozer else WHITE,
                    tip="Keep the vehicle and its nearest enabled stakes in view as it moves.")
        if self.follow_dozer and dozer is None:
            self.text(192,98,"Waiting for vehicle",DIM,11,"center",
                      tip="The map will follow when a compatible vehicle sends a fresh position.")
        if not self.points and not tracking:
            self.text(W/2,179,"No known sticks in this group",WHITE,16,"center",True)
            self.text(W/2,209,"Choose another group or place a stick.",DIM,13,"center")
            return
        terrain=None
        mesh=False
        center,scale=self.center,self.scale
        if self.terrain_layer:
            path=self.terrain.capture or self.state.save_path
            terrain,status=self.topography.update(path,center,scale,self.tilt)
            mesh=self.terrain_layer=="mesh" and terrain is not None
            if mesh and not terrain.faces:
                mesh=False
                terrain=None
                status="No connected terrain samples for a mesh"
            if mesh:
                height=terrain.ground_at(*center[:2])
                center=(*center[:2],height if height is not None else (terrain.low+terrain.high)/2)
                status+="  •  3D mesh"
            elif terrain and terrain.contours:
                status+=f"  •  {terrain.interval:g} m contours"
            elif terrain and terrain.high-terrain.low<.05:
                status+=f"  •  Near {terrain.low:.2f} m"
            self.text(13,442,status,DIM,11)

        def surface(point):
            height=terrain.ground_at(*point[:2])
            return (*point[:2],center[2] if height is None else height)

        if mesh and tracking:
            positions=[surface(dozer)]+[surface(self.points[key]) for key in stakes]
            projected=[project(point,center,self.yaw,self.tilt,1) for point in positions]
            vertical=max(abs(y-205) for _,y in projected)
            scale=min(scale,52/max(vertical,1))

        def screen(p):
            if mesh:
                return project(surface(p),center,self.yaw,self.tilt,scale)
            return map_position(p,center,self.yaw,self.tilt,scale)

        def line(a,b,color,width=1):
            coords=clip(screen(a),screen(b))
            if coords:
                c.create_line(*coords,fill=color,width=width)
        if terrain:
            step=terrain.step
            if mesh:
                self.draw_mesh(terrain,center,scale)
            else:
                for a,b in terrain.grid:
                    line(a,b,"#314e50")
                for a,b in terrain.contours:
                    line(a,b,"#92c4ab",2)
        else:
            step=10**math.floor(math.log10(47/self.scale))
            if step*self.scale<16:
                step*=5
            elif step*self.scale<30:
                step*=2
            x,z,y=self.center
            for i in range(-65,66):
                a=step*(round(x/step)+i)
                b=step*(round(z/step)+i)
                line((a,z-step*70,y),(a,z+step*70,y),"#203842")
                line((x-step*70,b,y),(x+step*70,b,y),"#203842")
        if self.selected in stakes:
            for j,color in links:
                if j in stakes and not self.excluded(j) and not self.excluded(self.selected):
                    line(self.points[self.selected],self.points[j],color,2)
        boxes=[]
        colors=dict(links)
        for j in stakes:
            if self.excluded(j) and j!=self.selected:
                continue
            color=colors.get(j,WHITE)
            x,y=screen(self.points[j])
            if not (32<x<W-32 and 118<y<308):
                continue
            if j==self.target and not tracking:
                c.create_oval(x-11,y-6,x+11,y+6,outline=color,width=2)
            label=next((x+dx for dx in (0,-44,44,-88,88) if 30<x+dx<W-30
                        and all(abs(x+dx-u)>40 or abs(y-v)>24 for u,v in boxes)),x)
            boxes.append((label,y))
            c.create_line(x,y,x,y-10,label,y-22,fill=color,width=2)
            self.tips.add(c.create_rectangle(label-19,y-38,label+19,y-17,fill=BG,outline=color,width=2),
                          "Center the map on this stake. Its color matches the connection below.")
            self.text(label,y-28,str(j),color,13,"center",True)
            self.hot.append((label-19,y-38,label+19,y-17,lambda k=j:self.aim(k)))
        if dozer is not None:
            self.draw_dozer(screen(dozer))
        self.text(17,305,f"Grid {step:g} m",DIM,11,tip="Horizontal distance between adjacent grid lines.")
        self.button(105,292,83,"Contours",lambda:self.toggle_topography("contours"),
                    GOLD if self.terrain_layer=="contours" else WHITE,
                    tip="Show lines that connect points of equal ground elevation.")
        self.button(194,292,83,"3D mesh",lambda:self.toggle_topography("mesh"),
                    GOLD if self.terrain_layer=="mesh" else WHITE,
                    tip="Show the terrain surface in 3D using the available elevation samples.")
        self.button(349,87,42,"Fit",lambda:self.aim(self.selected,True),
                    tip="Zoom to fit the selected stake and nearby connections.")
        if tracking:
            self.text(17,98,"Nearest stakes",WHITE,12,"w",True,tip="Shows the closest enabled stakes to the tracked vehicle.")
            px,pz,_=dozer
        else:
            self.text(17,98,f"Target  #{self.target}",WHITE,12,"w",True,tip="Stake the map is centered on.")
            px,pz,_=self.points[self.target]
        self.text(W-17,305,f"X {px:.2f}   Z {pz:.2f}",DIM,11,"e",
                  tip="Horizontal game-world coordinates in metres for the centered stake or followed vehicle.")

    def fold_panel(self):
        self.fold=not self.fold
        if not self.fold:
            self.place(self.root.winfo_x(),self.root.winfo_y(),self.pixels(H))
        self.draw()

    def draw(self):
        self.tips.items.clear()
        self.c.config(width=self.pixels(W),height=self.pixels(40 if self.fold else H))
        self.draw_contents()
        factor=self.text_size/100
        self.c.scale("all",0,0,factor,factor)
        self.tips.refresh()

    def draw_contents(self):
        c=self.c
        c.delete("all")
        self.hot=[]
        t=self.text
        c.create_rectangle(0,0,W,40,fill="#20323e",outline="")
        t(13,20,"GRADE ASSIST",WHITE,15,bold=True)
        status="PREVIEW" if self.preview else self.watch.branch or "LOG READER"
        if self.watch.closed and not self.preview:
            status="LAST SESSION"
        if self.app_release:
            self.button(124,7,103,"Update available",self.show_app_updates,GOLD,tip="View the available companion update.")
        else:
            t(124,20,status,GOLD,11,bold=True,tip="Dirt Town branch and build number, or the current connection status.")
        self.tips.add(c.create_rectangle(285,7,327,33,fill="#314957" if self.display_open else "#253947",outline=""),
                      "Settings for text size, tooltips, Live Terrain and updates.")
        c.create_text(306,20,text="⚙",fill=GOLD if self.display_open else WHITE,
                      font=("Segoe UI Symbol",-self.pixels(21)),tags=("settings_gear",))
        self.hot.append((285,7,327,33,self.display))
        self.button(334,7,30,"+" if self.fold else "−",self.fold_panel,
                    tip="Expand Grade Assist." if self.fold else "Collapse Grade Assist to its title bar.")
        self.button(369,7,30,"×",self.root.destroy,tip="Close the companion. Press F6 in Dirt Town to reopen it.")
        if self.fold:
            return
        if self.display_open:
            if self.app_updates_open:
                self.draw_app_updates()
                return
            if self.live_setup_open:
                self.draw_live_setup()
                return
            t(18,73,"Settings",WHITE,19,bold=True)
            t(18,118,"Text size",DIM,14,bold=True)
            for i,size in enumerate(self.text_sizes):
                self.button(18+76*i,140,68,f"{size}%",lambda value=size:self.set_text_size(value),
                            GOLD if size==self.text_size else WHITE,
                            tip=f"Scale the panel and its tooltip text to {size}%.")
            if self.display_error:
                t(18,185,"Could not save your display settings.",GOLD)
            c.create_line(18,208,390,208,fill="#304651")
            self.button(18,226,169,"Live Terrain Setup",self.live_setup_view,
                        tip="Manage the optional bridge that reads terrain from the running game.")
            self.button(18,269,169,"App Updates",self.show_app_updates,GOLD if self.app_release else WHITE,
                        tip="Check for a newer Grade Assist companion build.")
            crawler_version=self.watch.mod_versions.get("gradeassist_crawler")
            if crawler_version is not None and not self.watch.closed:
                t(18,326,f"Loaded dozer  •  Crawler v{crawler_version}",DIM,14,bold=True,
                  tip="Version of the crawler package recorded in the current game log.")
            self.button(18,360,169,"Tooltips on" if self.tips.enabled else "Tooltips off",
                        self.toggle_tooltips,GOLD if self.tips.enabled else WHITE,
                        tip="Show or hide hover help throughout Grade Assist. This choice is saved.")
            self.button(18,500,86,"Done",self.display,tip="Return to the grade view.")
            return
        s=self.state
        mode=s.groups[s.area][0]
        t(13,59,f"{(s.site or 'Waiting for site')[:15]}   /   {mode} {s.area}",DIM,13,
          tip="Current Dirt Town site and grade-stick group. The number is the group's index.")
        view_label="Pad map" if self.terrain.is_pad else "Terrain profile"
        self.button(208,46,115,"Stick view" if self.terrain.active else view_label,self.terrain.switch,GOLD,
                    tip="Switch between the stake map and the pad or road terrain view.")
        self.button(330,46,32,"‹",lambda:self.group(-1),tip="Show the previous grade-stick group.")
        self.button(367,46,32,"›",lambda:self.group(1),tip="Show the next grade-stick group.")
        if self.terrain.active:
            self.terrain.draw()
            return
        links=neighbours(self.points,self.selected)
        self.scene(links)
        if self.points:
            k=self.selected
            p=self.points[k]
            t(13,345,f"#{k}   Selected",WHITE,15,bold=True,tip="Selected stake number. Connections are measured from this stake.")
            t(150,345,f"Height  {p[2]:.2f} m",DIM,tip="Target elevation at the stake's height mark.")
            self.button(326,332,73,"Off" if self.excluded(k) else "On",lambda:self.toggle(k),
                        GOLD if self.excluded(k) else WHITE,tip="Include or exclude this stake in Grade Assist.")
            for i,(j,color) in enumerate(links):
                y=382+40*i
                disabled=self.excluded(j)
                if disabled:
                    color=OFF
                t(13,y,f"→ {j}",color,15,bold=True,tip="Connected stake number. Its color matches the marker on the map.")
                run,rise,grade=measure(p,self.points[j])
                if disabled or self.excluded(k):
                    t(72,y,"Excluded",DIM,tip="A stake in this connection is switched off in Grade Assist.")
                else:
                    t(67,y,f"{run:.2f} m",WHITE,14,tip="Horizontal distance from the selected stake to this stake.")
                    t(210,y,"—" if grade is None else f"{grade:+.2f}%",color,14,"e",True,
                      tip="Target slope from the selected stake. Positive goes uphill, negative goes downhill.")
                if not disabled:
                    self.button(217,y-13,48,"Zoom",lambda n=j:self.aim(n),color,tip="Center the map on this stake.")
                    self.button(270,y-13,52,"Select",lambda n=j:self.select(n),color,tip="Use this stake as the origin for the connection list.")
                self.button(326,y-13,73,"Off" if disabled else "On",lambda n=j:self.toggle(n),DIM if disabled else WHITE,
                            tip="Include or exclude this stake in Grade Assist.")
            if not links:
                t(13,383,"No known neighbours",DIM)
        t(13,458,"Partial group" if s.area in s.partial else "Placement order",DIM,12,
          tip="Only some of the group's stakes are known." if s.area in s.partial else
              "Road connections follow the order in which the stakes were placed.")
        t(396,458,"Drag to orbit   •   Auto zoom" if self.follow_dozer else
          "Drag to orbit   •   Wheel to zoom",DIM,12,"e")
        c.create_line(12,476,W-12,476,fill="#304651")
        if self.last_game and not self.preview:
            self.button(12,488,151,f"Game stick  #{self.last_game[1]}",self.back,
                        tip="Return to the last stake selected in Dirt Town.")
        else:
            t(12,501,"Use height mode to focus",GOLD,12)
        self.button(173,488,108,"Reset filters",self.reset,tip="Re-enable excluded stakes in the companion.")
        self.button(287,488,111,"Next stick",lambda:self.cycle(1),tip="Select the next stake in placement order.")
        t(13,530,"Panel only   •   Grades run from white to colour",DIM,12)

    def draw_app_updates(self):
        self.text(18,73,"App Updates",WHITE,19,bold=True)
        self.text(18,114,f"Installed {app_update.VERSION}",DIM,13,tip="Version of the Grade Assist companion you are running.")
        self.text(18,146,self.app_update_status or "Check for a newer Windows build.",DIM,13)
        if self.app_check is None:
            self.button(18,176,145,"Check now",self.check_app_updates,tip="Look for a newer Grade Assist release on GitHub.")
        if self.app_release:
            self.button(183,176,173,"Open GitHub release",self.open_app_release,GOLD,
                        tip="Open the release page to view the changes and download the build.")
        self.button(18,500,86,"Back",self.close_app_updates,tip="Return to settings.")

    def close_app_updates(self):
        self.app_updates_open=False
        self.draw()

    def draw_live_setup(self):
        t=self.text
        active=(self.live_game/live_setup.MARKER).is_file()
        t(18,73,"Live Terrain",WHITE,19,bold=True)
        t(18,113,"Refresh road and pad totals every 3 seconds.",DIM,13,
          tip="Live scans update from the running game when a supported sampler is active.")
        t(18,138,"Requires the updated Grade Assist crawler dozer.",DIM,13)
        t(18,170,"This installs the optional game-side bridge and",DIM,13)
        t(18,192,"enables Extended Luau for the game’s scripts.",DIM,13)
        t(18,224,"Close Dirt Town before changing this setting.",DIM,13)
        t(18,268,"Game folder",WHITE,14,bold=True)
        path=str(self.live_game)
        for i in range(0,min(len(path),104),52):
            t(18,295+20*(i//52),path[i:i+52],DIM,11)
        self.button(18,333,141,"Choose folder",self.choose_game_folder,
                    tip="Select the folder containing dirttown.exe.")
        label="Disable Live Terrain" if active else "Enable Live Terrain"
        if self.loader_check is None:
            self.button(18,370,180,label,lambda:self.configure_live(not active),GOLD,
                        tip="Install or remove the app-managed Live Terrain components while Dirt Town is closed.")
            if active and live_setup.bridge_update_available(self.live_game):
                self.button(207,370,164,"Update bridge",lambda:self.configure_live(True),GOLD,
                            tip="Install the bridge bundled with this version of Grade Assist.")
        if active:
            auto="Auto-update on" if loader_update.automatic() else "Auto-update off"
            self.button(18,409,163,auto,self.toggle_loader_updates,
                        tip="Choose whether compatible loader updates install automatically while Dirt Town is closed.")
            if self.loader_check is None:
                self.button(194,409,170,"Check & install",self.check_loader,
                            tip="Look for and install a loader update compatible with this game build.")
            status="Checking for compatible loader…" if self.loader_check else loader_update.status()
            if not status and loader_update.automatic():
                status="Checks run while Dirt Town is closed."
            t(18,458,status,DIM,11)
        self.button(18,500,86,"Back",self.live_setup_view,tip="Return to settings.")

    def reset(self):
        self.disabled.clear()
        self.draw()

    def cycle(self,step):
        ids=sorted(k for k in self.points if k==self.selected or not self.excluded(k))
        if ids:
            self.select(ids[(ids.index(self.selected)+step)%len(ids)])


def run_panel(game_pid=None):
    from auto_start import claim, kernel
    if not claim("panel"):
        return
    window=tk.Tk()
    panel=Panel(window)
    window.after(0,panel.check_app_updates)
    if game_pid is not None:
        game=kernel.OpenProcess(0x100000, False, game_pid)
        def check_game():
            if game and kernel.WaitForSingleObject(game,0)==0:
                kernel.CloseHandle(game)
                window.destroy()
            elif game:
                window.after(750,check_game)
        check_game()
    window.mainloop()


if __name__=="__main__":
    import sys
    game_pid=int(sys.argv[2]) if len(sys.argv)==3 and sys.argv[1]=="--game" else None
    run_panel(game_pid)
