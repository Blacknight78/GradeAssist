"""Numerical cut and fill estimates over a pad or road footprint."""
from dataclasses import dataclass
from math import ceil, dist, isclose

from pad import cross
from survey import measure


@dataclass(frozen=True)
class Earthwork:
    cut: float
    fill: float
    area: float
    covered: float
    readings: int
    balanced_height: float | None = None


def estimate(ground, samples, area):
    return accumulate(((target,weight,ground.height(x,z)) for x,z,target,weight in samples),area)


def accumulate(samples, area):
    cut = fill = covered = elevation_volume = 0.
    readings = 0
    missing = False
    for target,weight,height in samples:
        if height is None:
            missing = True
            continue
        covered += weight
        elevation_volume += height * weight
        readings += 1
        difference = height - target
        cut += max(0., difference) * weight
        fill += max(0., -difference) * weight
    balanced_height = None
    if covered > 0 and not missing and isclose(covered,area):
        balanced_height = elevation_volume / covered
    return Earthwork(cut, fill, area, min(covered, area), readings, balanced_height)


def road_earthwork(ground, a, b, width):
    run,_,_=measure(a,b)
    return estimate(ground,road_samples(a,b,width),run*width)


def road_samples(a,b,width,*,live=False):
    run, rise, _ = measure(a, b)
    if run <= 1e-6 or width <= 0:
        raise ValueError("Road needs two distinct stakes and a positive width")
    # Oversample the 0.25 m terrain cells to reduce bias from the strip's bearing.
    spacing = .35 if live else .125
    along = min(48 if live else 512, ceil(run / spacing))
    across = min(32 if live else 256, ceil(width / spacing))
    nx, nz = -(b[1]-a[1])/run, (b[0]-a[0])/run
    area = run * width
    weight = area / (along * across)

    for i in range(along):
        fraction = (i+.5) / along
        x = a[0] + fraction * (b[0]-a[0])
        z = a[1] + fraction * (b[1]-a[1])
        target = a[2] + fraction * rise
        for j in range(across):
            offset = width * ((j+.5)/across - .5)
            yield x+nx*offset, z+nz*offset, target, weight


def pad_earthwork(ground, pad):
    return estimate(ground,pad_samples(pad),pad.area)


def pad_samples(pad,*,live=False):
    # Subdivide each target triangle into equal-area triangles and sample their centroids.
    budget = 1536 if live else 32768
    if live and len(pad.triangles)>budget:
        return
    limit = max(1, int((budget / len(pad.triangles))**.5))
    for a,b,c in pad.triangles:
        longest = max(dist(a[:2],b[:2]), dist(a[:2],c[:2]), dist(b[:2],c[:2]))
        side = min(limit, ceil(longest / (.35 if live else .25)))
        weight = cross(a,b,c) / (2 * side**2)
        for i in range(side):
            for j in range(side-i):
                for offset in ((1/3, 2/3) if i+j<side-1 else (1/3,)):
                    u,v = (i+offset)/side, (j+offset)/side
                    x,z,target = (a[k]+u*(b[k]-a[k])+v*(c[k]-a[k]) for k in range(3))
                    yield x,z,target,weight
