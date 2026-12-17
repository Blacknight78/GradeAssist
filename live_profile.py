"""Local request and response for the optional Dirt Town live sampler."""
import math
import time
from pathlib import Path
from uuid import uuid4

from survey import HOME

REQUEST = HOME / "grade-assist-live-request.txt"
RESPONSE = HOME / "grade-assist-live-response.txt"
PLUGIN = Path(r"C:\Program Files (x86)\Steam\steamapps\common\Dirt Town\mods\ga_live_bridge\grade_assist_live.dll")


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
