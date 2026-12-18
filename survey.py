"""Read-only Dirt Town grade measurements. No process access or game writes."""
from pathlib import Path
from dataclasses import dataclass
import math, os, re, struct, time

HOME = Path(os.environ.get("APPDATA", ".")) / "Dirt Town"
LOG = HOME / "dirttown.log"
EVENT = re.compile(r"tick \d+ stick (\d+) (planted |pulled |height mode |leaves height mode |)at \(([-.\d]+), ([-.\d]+)\), mark ([-.\d]+) m,(?: [+-]?\d+ steps,)? area (\d+)")
MOD_LOADED = re.compile(r"^mod: loaded '([^']+)' (\d+) from ")
BELT = re.compile(r"tick \d+ belt (.+)")
HEADER = struct.Struct("<BII")
POINT = struct.Struct("<4fiI")
DOZER_PREFIX = "mod gradeassist_cat_d8: print: Grade Assist D8 | Live ground"
METRES = r"(-?\d+(?:\.\d+)?) m"
DOZER = re.compile(
    rf"{re.escape(DOZER_PREFIX)}: {METRES} \| Sample \d+ \| X {METRES} \| Z {METRES}"
)
DOZER_TIMEOUT = 10
VEHICLE = re.compile(
    rf"mod ([^:\r\n]{{1,128}}): print: Grade Assist v1 \| Instance ([\w.-]{{1,64}})"
    rf" \| Occupied ([01]) \| (?:Ground {METRES} \| X {METRES} \| Z {METRES}|Ground unavailable)",
    re.ASCII,
)


@dataclass(frozen=True)
class VehicleReading:
    position: tuple
    occupied: bool
    seen: float


def measure(a, b):
    run = math.hypot(b[0]-a[0], b[1]-a[1])
    rise = b[2]-a[2]
    return run, rise, 100*rise/run if run > 1e-6 else None


def read_save(path):
    # Eight variable-length groups immediately precede the terrain block.
    # Require a full unique match, including height step and ID checks.
    with path.open("rb") as f:
        data = f.read(8*1024*1024)
    end = data.find(b"DIGOVRLY")-4
    if not data.startswith(b"DIGSAVEG") or end < 72:
        raise ValueError("Unsupported save")
    matches = []
    for start in range(end-72, max(-1, end-73-24*32768), -24):
        pos, groups = start, []
        for g in range(8):
            if pos+9 > end:
                break
            road, next_id, count = HEADER.unpack_from(data,pos)
            pos += 9
            if road > 1 or not count < next_id or count > 4096 or pos+24*count > end:
                break
            points = {}
            for _ in range(count):
                x,z,y,base,steps,key = POINT.unpack_from(data,pos)
                pos += 24
                if not (0 < key < next_id and key not in points and
                        all(abs(v)<1e6 for v in (x,z,y,base)) and
                        abs(y-base-steps*.02)<.002):
                    break
                points[key] = (x,z,y)
            if len(points)!=count:
                break
            groups.append(("Road" if road else "Pad",points))
        if len(groups)==8 and pos==end:
            matches.append(groups)
    if len(matches)!=1:
        raise ValueError("Unknown group layout")
    return matches[0]


class Survey:
    def __init__(self):
        self.groups = [("Road",{}) for _ in range(8)]
        self.area = 0
        self.focus = None
        self.status = "Waiting for a site"
        self.site = ""
        self.partial = set()
        self.pending = False
        self.selection_event = None
        self.save_path = None
        self.picks = [[] for _ in range(8)]
        self.pending_dump = None
        self.capture_path = None
        self.dozer = None
        self.dozer_seen = 0
        self.vehicles = {}
        self.active_vehicle = None
        self.grade_stick_in_hand = False

    @property
    def tracked_vehicle(self):
        reading=self.vehicles.get(self.active_vehicle)
        if reading:
            return self.active_vehicle,reading.position
        return None,self.dozer

    def update_vehicle(self,reading):
        mod,instance,occupied,ground,x,z=reading.groups()
        key=(mod,instance)
        before=self.tracked_vehicle
        point=tuple(map(float,(x,z,ground))) if ground is not None else ()
        if point and all(abs(value)<1e6 for value in point):
            self.vehicles[key]=VehicleReading(point,occupied=="1",time.monotonic())
        else:
            self.vehicles.pop(key,None)
        self.choose_vehicle()
        return before!=self.tracked_vehicle

    def choose_vehicle(self):
        if self.vehicles:
            self.active_vehicle=max(self.vehicles,key=lambda key:(
                self.vehicles[key].occupied,key==self.active_vehicle,self.vehicles[key].seen))
        else:
            self.active_vehicle=None

    def expire_vehicles(self,clear=False):
        before=self.tracked_vehicle
        cutoff=time.monotonic()-DOZER_TIMEOUT
        if clear or self.dozer_seen<cutoff:
            self.dozer=None
        for key,reading in list(self.vehicles.items()):
            if clear or reading.seen<cutoff:
                del self.vehicles[key]
        self.choose_vehicle()
        return before!=self.tracked_vehicle

    def load(self,path):
        self.__init__()
        self.save_path = path
        self.site = path.stem
        try:
            self.groups = read_save(path)
            self.status = "Save snapshot"
            self.area = max(range(8),key=lambda i:len(self.groups[i][1]))
        except (ValueError,OSError):
            self.status = "Save unavailable  /  edits only"
            self.partial.update(range(8))

    def feed(self,line):
        if line.startswith("save: wrote ") and " at tick " in line:
            path = Path(line[12:].split(" at tick ",1)[0])
            if (path.suffix==".save" and path.parent.name=="saves"
                    and path.parent.parent.name.isdigit() and path.parent.parent.parent==HOME):
                self.save_path=path
                return True
        if line.startswith("save: loaded at tick ") and " from " in line:
            path = Path(line.rsplit(" from ",1)[1].strip())
            if (path.name.endswith(".save") and path.parent.name=="saves"
                    and path.parent.parent.name.isdigit() and path.parent.parent.parent==HOME):
                self.load(path)
                self.pending = True
                return True
        site = re.match(r"site '(.+)' loaded in ",line)
        if site:
            if not self.pending:
                self.__init__()
            self.pending = False
            if site[1]!="start":
                self.site = site[1]
                if self.status=="Waiting for a site":
                    self.status="Watching for placements"
            return True
        if self.site:
            belt = BELT.fullmatch(line)
            if belt:
                was_held = self.grade_stick_in_hand
                self.grade_stick_in_hand = belt[1] == "sticks"
                return was_held != self.grade_stick_in_hand
            if " | Instance " in line and "Grade Assist v1" in line:
                reading=VEHICLE.fullmatch(line)
                return self.update_vehicle(reading) if reading else False
            if line.startswith(DOZER_PREFIX):
                reading = DOZER.fullmatch(line)
                previous = self.dozer
                if reading:
                    ground,x,z = map(float, reading.groups())
                    self.dozer = (x,z,ground) if all(map(math.isfinite,(x,z,ground))) else None
                    self.dozer_seen = time.monotonic()
                elif line.startswith(DOZER_PREFIX + " unavailable | Sample "):
                    self.dozer = None
                return previous != self.dozer
            started = re.fullmatch(r"mark tick \d+ -> (.+)", line)
            if started:
                path = Path(started[1])
                if (path.parent.name=="dumps" and path.parent.parent.name.isdigit()
                        and path.parent.parent.parent==HOME):
                    self.pending_dump=path
            completed = re.fullmatch(r"debug dump done in .+? -> (.+)", line)
            if completed and self.pending_dump:
                path = Path(completed[1])
                if path == self.pending_dump.with_suffix(".zip"):
                    self.capture_path=path
                elif path == self.pending_dump:
                    self.capture_path=path/"ground.overlay"
                else:
                    return False
                self.pending_dump=None
                return True
        if not line.startswith("tick ") or "stick" not in line:
            return False
        host = re.match(r"tick \d+ sticks area ([0-7]) from the host: (\d+) stick\(s\), (road|pad)",line)
        if host:
            a = int(host[1])
            self.save_path=None
            self.picks[a].clear()
            self.groups[a] = (host[3].title(),{})
            if int(host[2]):
                self.partial.add(a)
            else:
                self.partial.discard(a)
            self.status = "Multiplayer  /  local events only"
            self.focus = None
            return True
        m = EVENT.match(line)
        if m and int(m[6])<8:
            if m[2] in ("height mode ", "planted "):
                self.selection_event = line
            key, a = int(m[1]), int(m[6])
            if m[2] in ("height mode ", "planted "):
                self.picks[a]=[i for i in self.picks[a] if i!=key][-1:]+[key]
            elif m[2]=="pulled " and key in self.picks[a]:
                self.picks[a].remove(key)
            points = self.groups[a][1]
            self.area = a
            if m[2]=="pulled ":
                points.pop(key,None)
                self.focus = None
            else:
                x,z,y = map(float,m.group(3,4,5))
                if key in points and math.hypot(points[key][0]-x,points[key][1]-z)<.008:
                    x,z = points[key][:2]
                points[key]=(x,z,y)
                self.focus=key
            self.status = "Last event  /  stick "+str(key)
            return True
        m = re.match(r"tick \d+ (sticks in hand:|sticks read as (road|pad),|\d+ stick\(s\) cleared,) area ([0-7])",line)
        if m:
            a = self.area = int(m[3])
            self.focus = None
            if m[2]:
                self.groups[a]=(m[2].title(),self.groups[a][1])
            elif "cleared" in m[1]:
                self.picks[a].clear()
                self.groups[a][1].clear()
                self.partial.discard(a)
            self.status="Group selected"
            return True
        return False

    def rows(self):
        points=self.groups[self.area][1]
        ids=sorted(points)
        return [(i,j,*measure(points[i],points[j])) for i,j in zip(ids,ids[1:])]


class Watch:
    def __init__(self, path=LOG):
        self.path=path
        self.survey=Survey()
        self.identity=None
        self.offset=0
        self.branch=""
        self.closed=False
        self.mod_versions={}

    def poll(self):
        changed=False
        with self.path.open("rb") as f:
            stat=os.fstat(f.fileno())
            identity=(stat.st_dev,stat.st_ino,getattr(stat,"st_birthtime_ns",None))
            replay=identity!=self.identity or stat.st_size<self.offset
            if replay:
                self.__init__(self.path)
                self.identity=identity
                changed=True
            f.seek(self.offset)
            for raw in f:
                if not raw.endswith(b"\n"):
                    break
                self.offset+=len(raw)
                line=raw.decode("utf8","replace").strip()
                loaded=MOD_LOADED.match(line)
                if loaded:
                    self.mod_versions[loaded[1]]=int(loaded[2])
                    changed=True
                if line.startswith("exit: code"):
                    self.closed=True
                    changed=True
                if line.startswith("steam: "):
                    b=re.search(r"build (\d+), branch (\w+)",line)
                    if b:
                        self.branch=b[2]+"  "+b[1]
                        changed=True
                if self.survey.feed(line):
                    changed=True
        return self.survey.expire_vehicles(replay or self.closed) or changed
