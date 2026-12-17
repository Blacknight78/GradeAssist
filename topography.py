"""Contours and surface triangles from recorded terrain cells."""
import math
import struct
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from zipfile import BadZipFile

from terrain_scan import Ground
from terrain_view import snapshot


@dataclass
class TerrainPatch:
    step: float
    samples: dict
    grid: list
    contours: list
    faces: list
    interval: float
    low: float
    high: float

    def ground_at(self,x,z):
        step=self.step
        left,top=math.floor(x/step)*step,math.floor(z/step)*step
        u,v=(x-left)/step,(z-top)/step
        if u>=v:
            vertices=[(left,top,1-u),(left+step,top,u-v),(left+step,top+step,v)]
        else:
            vertices=[(left,top,1-v),(left+step,top+step,u),(left,top+step,v-u)]
        height=0
        for px,pz,weight in vertices:
            if weight:
                sample=self.samples.get((px,pz))
                if sample is None:
                    return None
                height+=weight*sample
        return height


def scan(key):
    source,step,origin_x,origin_z=key
    path=source[0]
    ground=Ground(path) if path.suffix.lower()==".save" else Ground.from_capture(path)
    xs=[origin_x+i*step for i in range(-24,25)]
    zs=[origin_z+i*step for i in range(-24,25)]
    rows=[[(x,z,ground.height(x,z)) for x in xs] for z in zs]
    if snapshot(path)!=source:
        raise ValueError("Terrain source changed during scan")
    grid=[]
    contours=[]
    faces=[]
    samples={(x,z):h for row in rows for x,z,h in row if h is not None}
    if not samples:
        return None
    low,high=min(samples.values()),max(samples.values())
    interval=max(.5,2**math.ceil(math.log2(max(.5,(high-low)/12))))
    for row in rows+list(zip(*rows)):
        grid.extend((a,b) for a,b in zip(row,row[1:]) if a[2] is not None and b[2] is not None)
    for upper,lower in zip(rows,rows[1:]):
        for a,b,c,d in zip(upper,upper[1:],lower,lower[1:]):
            for triangle in ((a,b,d),(a,d,c)):
                elevations=[point[2] for point in triangle]
                if None in elevations:
                    continue
                faces.append(triangle)
                first=math.floor(min(elevations)/interval)+1
                last=math.floor(max(elevations)/interval)
                for level in range(first,last+1):
                    height=level*interval
                    ends=[]
                    for p,q in zip(triangle,triangle[1:]+triangle[:1]):
                        if min(p[2],q[2])<height<=max(p[2],q[2]):
                            t=(height-p[2])/(q[2]-p[2])
                            ends.append((p[0]+t*(q[0]-p[0]),p[1]+t*(q[1]-p[1]),height))
                    if len(ends)==2 and ends[0]!=ends[1]:
                        contours.append(tuple(ends))
    return TerrainPatch(step,samples,grid,contours,faces,interval,low,high)


class Topography:
    def __init__(self):
        self.worker=ThreadPoolExecutor(max_workers=1)
        self.job=self.request=self.result_key=self.result=None
        self.failed=False

    def update(self,path,center,scale,tilt):
        if self.job and self.job.done():
            try:
                self.result=self.job.result()
                self.failed=False
            except (OSError,ValueError,struct.error,OverflowError,BadZipFile):
                self.result=None
                self.failed=True
            self.result_key=self.request
            self.job=None
        try:
            source=snapshot(path) if path else None
        except OSError:
            source=None
        if source is None:
            return None,"Waiting for saved terrain or a debug dump"
        # Capture tiles are 8 m wide. Keep sample spacing below that
        # so a mesh edge cannot bridge a missing tile.
        step=min(4,max(.5,2**math.ceil(math.log2(8/(scale*math.sin(tilt))))))
        stride=step*8
        key=(source,step,round(center[0]/stride)*stride,round(center[1]/stride)*stride)
        if key!=self.request and self.job is None:
            self.request=key
            self.job=self.worker.submit(scan,key)
        if self.result_key!=key:
            return None,"Reading terrain…"
        if self.failed:
            return None,"Could not read the terrain snapshot"
        if self.result is None or not self.result.grid:
            return None,"No captured terrain in this area"
        label="Saved terrain" if path.suffix.lower()==".save" else "Dump terrain"
        return self.result,label
