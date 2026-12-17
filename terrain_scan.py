"""Read-only Valley survey report for Dirt Town terrain overlay v36."""
import json, math, re, struct, zlib
from datetime import datetime
from pathlib import Path
from survey import HOME, read_save, measure


class Ground:
    def __init__(self,path):
        self.load(path.read_bytes())

    @classmethod
    def from_capture(cls, path):
        from zipfile import ZipFile
        if path.suffix.lower() != ".zip":
            return cls(path)
        with ZipFile(path) as archive:
            files = [info for info in archive.infolist()
                     if info.filename.replace("\\", "/").rsplit("/", 1)[-1] == "ground.overlay"]
            if len(files) != 1:
                raise ValueError("Expected one ground.overlay in the dump")
            ground = cls.__new__(cls)
            ground.load(archive.read(files[0]))
        return ground

    def load(self, data):
        start=data.index(b'DIGOVRLY')
        if struct.unpack_from('<I4xf',data,start+8)!=(36,.25):
            raise ValueError('Unsupported terrain layout')
        self.data=data[start:]
        self.tiles={}

    def tile(self,x,z):
        if (x,z) not in self.tiles:
            cells=None
            for hit in re.finditer(re.escape(struct.pack('<ii',x,z)),self.data):
                j=hit.end()
                if j+11>len(self.data):
                    continue
                tag,n,m=struct.unpack_from('<3sII',self.data,j)
                if (tag,m) not in ((b'\1\0\0',32768),(b'\2\0\0',36864)):
                    continue
                try:
                    raw=zlib.decompress(self.data[j+11:j+11+n])
                except zlib.error:
                    continue
                if len(raw)==m:
                    cells=raw
                    break
            self.tiles[x,z]=cells
        return self.tiles[x,z]

    def height(self,x,z):
        u,v=math.floor(x*4),math.floor(z*4)
        tile=self.tile(u//32,v//32)
        if tile is None:
            return None
        h=sum(struct.unpack_from('<f12x4f',tile,32*(u%32+32*(v%32))))
        return h if abs(h)<10000 else None

    def profile(self,a,b):
        run,rise,_=measure(a,b)
        if run<=1e-6:
            raise ValueError('Coincident endpoints')
        for i in range(math.ceil(run*4)+1):
            d=min(i/4,run)
            f=d/run
            ground=self.height(a[0]+f*(b[0]-a[0]),a[1]+f*(b[1]-a[1]))
            yield [d,ground,a[2]+f*rise]


def report(path):
    stamp=path.stat().st_mtime_ns
    pts=read_save(path)[0][1]
    terrain=Ground(path)
    profiles={}
    for i,a in pts.items():
        for j,b in pts.items():
            if i>=j:
                continue
            rows=list(terrain.profile(a,b))
            profiles[f'{i} → {j}']=rows
            print(i,j,len(rows),'missing',sum(r[1] is None for r in rows))
    if stamp!=path.stat().st_mtime_ns:
        raise RuntimeError('Save changed during scan')
    raw=Path(__file__).with_name('profile_template.html').read_text(encoding='utf8')
    html=raw.replace('PROFILE_DATA',json.dumps(profiles,allow_nan=False)).replace('SAVE_DATE',datetime.fromtimestamp(stamp/1e9).strftime('%d %b %Y · %H:%M'))
    Path(__file__).with_name('Valley-profile.html').write_text(html,encoding='utf8')


if __name__=='__main__':
    report(next(HOME.glob('*/saves/valley.save')))
