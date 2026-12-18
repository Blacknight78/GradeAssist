"""Local request and response for the optional Dirt Town live sampler."""
import ctypes
import math
import os
import struct
import time
from pathlib import Path
from uuid import uuid4

from earthwork import accumulate, pad_samples, road_samples
from survey import HOME, measure

REQUEST = HOME / "grade-assist-live-request.txt"
RESPONSE = HOME / "grade-assist-live-response.txt"
AREA_REQUEST = HOME / "grade-assist-area-request.txt"
AREA_RESPONSE = HOME / "grade-assist-area-response.txt"
PLAYER_POSITION = struct.Struct("<IIQdd")

if os.name == "nt":
    _kernel = ctypes.WinDLL("kernel32")
    _kernel.OpenFileMappingW.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_wchar_p]
    _kernel.OpenFileMappingW.restype = ctypes.c_void_p
    _kernel.MapViewOfFile.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_size_t]
    _kernel.MapViewOfFile.restype = ctypes.c_void_p
    _kernel.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    _kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    _kernel.GetTickCount64.restype = ctypes.c_uint64


def read_player_position():
    if os.name != "nt":
        return None
    read_access = 4
    handle = _kernel.OpenFileMappingW(read_access, False, r"Local\DirtTownGradeAssistPlayerV1")
    if not handle:
        return None
    try:
        view = _kernel.MapViewOfFile(handle, read_access, 0, 0, PLAYER_POSITION.size)
        if not view:
            return None
        try:
            sequence, available, stamp, x, z = PLAYER_POSITION.unpack(ctypes.string_at(view, PLAYER_POSITION.size))
            confirmed = ctypes.c_uint32.from_address(view).value
            if (sequence == confirmed and sequence % 2 == 0 and available == 1
                    and 0 <= _kernel.GetTickCount64()-stamp <= 1000
                    and abs(x) < 1e6 and abs(z) < 1e6):
                return x, z
        finally:
            _kernel.UnmapViewOfFile(view)
    finally:
        _kernel.CloseHandle(handle)


class LiveProfile:
    def __init__(self):
        self.target = self.token = self.stamp = None
        self.rows = []
        self.last_request = 0

    def update(self, target):
        old_rows = self.rows
        if target != self.target:
            self.target = target
            self.token = uuid4().hex if target else None
            self.stamp = None
            self.rows = []
            self.last_request = 0
        if not target:
            return self.rows is not old_rows
        _, a, b = target
        now = time.monotonic()
        try:
            if now - self.last_request >= 2:
                tmp = REQUEST.with_suffix(".tmp")
                tmp.write_text(self.token+" "+" ".join(f"{n:.8f}" for n in (*a,*b)),encoding="ascii")
                tmp.replace(REQUEST)
                self.last_request = now
            stat = RESPONSE.stat()
            stamp = stat.st_mtime_ns
            if time.time_ns()-stamp > 8_000_000_000:
                self.rows = []
            elif stamp != self.stamp:
                nonce, values = RESPONSE.read_text(encoding="ascii").split()
                if nonce == self.token:
                    heights = [None if v=="-" else float(v) for v in values.split(",")]
                    if 2 <= len(heights) <= 129 and all(h is None or abs(h)<10000 for h in heights):
                        distance = math.dist(a,b)
                        self.rows = [(distance*i/(len(heights)-1),h) for i,h in enumerate(heights)]
                    self.stamp = stamp
        except (OSError,ValueError):
            if self.stamp is None or time.time_ns()-self.stamp > 8_000_000_000:
                self.rows = []
        return self.rows != old_rows


class LiveArea:
    def __init__(self):
        self.target = self.token = self.stamp = None
        self.heights = ()
        self.request = ""
        self.last_request = 0.

    def update(self,target,coords=()):
        previous=(self.token,self.stamp)
        if target!=self.target:
            self.target=target
            self.token=uuid4().hex if coords else None
            self.stamp=None
            self.last_request=0.
            self.heights=()
            self.count=len(coords)
            self.request=f"{self.token} "+" ".join(f"{x:.5f} {z:.5f}" for x,z in coords)
        if self.token:
            try:
                now=time.monotonic()
                if now-self.last_request>=2:
                    tmp=AREA_REQUEST.with_suffix(".tmp")
                    tmp.write_text(self.request,encoding="ascii")
                    tmp.replace(AREA_REQUEST)
                    self.last_request=now
                stamp=AREA_RESPONSE.stat().st_mtime_ns
                if (stamp!=self.stamp and AREA_RESPONSE.stat().st_size<=32768
                        and 0<=time.time_ns()-stamp<=8_000_000_000):
                    token,values=AREA_RESPONSE.read_text(encoding="ascii").split()
                    if token==self.token:
                        heights=tuple(None if field=="-" else float(field) for field in values.split(","))
                        if len(heights)==self.count and all(h is None or abs(h)<10000 for h in heights):
                            self.heights=heights
                            self.stamp=stamp
            except (OSError,ValueError):
                pass
        if self.stamp is not None and time.time_ns()-self.stamp>8_000_000_000:
            self.stamp=None
            self.heights=()
        return (self.token,self.stamp)!=previous


class LiveEarthwork(LiveArea):
    def __init__(self):
        super().__init__()
        self.samples=()
        self.rows=[]
        self.area=0.
        self.volume=None

    def update(self,target):
        coords=()
        if target!=self.target:
            self.samples=()
            if target:
                _,mode,geometry=target
                if mode=="Pad":
                    self.samples=tuple(pad_samples(geometry,live=True))
                    self.area=geometry.area
                else:
                    a,b,width=geometry
                    self.samples=tuple(road_samples(a,b,width,live=True))
                    self.area=measure(a,b)[0]*width
                coords=tuple((x,z) for x,z,_,_ in self.samples)
        if not super().update(target,coords):
            return False
        self.rows=[(x,z,h,mark) for (x,z,mark,_),h in zip(self.samples,self.heights)]
        self.volume=(accumulate(((mark,weight,h) for (_,_,mark,weight),h in zip(self.samples,self.heights)),self.area)
                     if self.heights else None)
        return True
