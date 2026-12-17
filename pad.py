"""Pad footprint and estimated target surface from ordered grade stakes."""
from dataclasses import dataclass
from functools import lru_cache
from math import ceil, hypot


def cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def intersects(a, b, c, d):
    if any(max(a[i], b[i]) < min(c[i], d[i]) or max(c[i], d[i]) < min(a[i], b[i])
           for i in (0, 1)):
        return False
    return cross(a, b, c) * cross(a, b, d) <= 0 and cross(c, d, a) * cross(c, d, b) <= 0


def weights(a, b, c, point):
    area = cross(a, b, c)
    return cross(b, c, point) / area, cross(c, a, point) / area, cross(a, b, point) / area


@dataclass(frozen=True)
class Pad:
    stakes: tuple
    triangles: tuple
    bounds: tuple
    area: float
    slope: tuple

    def target(self, x, z):
        for triangle in self.triangles:
            ratios = weights(*triangle, (x, z))
            if min(ratios) >= -1e-9:
                return sum(ratio * point[2] for ratio, point in zip(ratios, triangle))
        return None


@lru_cache(maxsize=8)
def build_pad(stakes):
    if len(stakes) < 3:
        raise ValueError("Place at least three pad stakes")
    points = [point for _, point in stakes]
    if len({point[:2] for point in points}) != len(points):
        raise ValueError("Pad stakes share a position")
    edges = list(zip(points, points[1:] + points[:1]))
    n = len(points)
    if any(intersects(a, b, c, d)
           for i, (a, b) in enumerate(edges)
           for j, (c, d) in enumerate(edges[i+2:], i+2)
           if (j+1) % n != i):
        raise ValueError("Place pad stakes in order around the edge")
    area = sum(cross(points[0], a, b) for a, b in edges) / 2
    if abs(area) < 1e-8:
        raise ValueError("Pad stakes need to enclose an area")
    if area < 0:
        points.reverse()

    # Clip convex ears while preserving concave boundaries and each stake's mark.
    triangles = []
    while len(points) > 3:
        for i, b in enumerate(points):
            a, c = points[i-1], points[(i+1) % len(points)]
            triangle = a, b, c
            if cross(*triangle) <= 1e-8:
                continue
            if any(min(weights(*triangle, point)) >= -1e-9
                   for point in points if point not in triangle):
                continue
            triangles.append(triangle)
            del points[i]
            break
        else:
            raise ValueError("Pad stakes need a clear perimeter")
    if cross(*points) <= 1e-8:
        raise ValueError("Pad stakes need a clear perimeter")
    triangles.append(tuple(points))
    xs = [point[0] for _, point in stakes]
    zs = [point[1] for _, point in stakes]
    slopes = []
    for (x,z,h), b, c in triangles:
        dx,dz,dh = b[0]-x,b[1]-z,b[2]-h
        ex,ez,eh = c[0]-x,c[1]-z,c[2]-h
        slopes.append(100*hypot(dh*ez-eh*dz,dx*eh-ex*dh)/(dx*ez-ex*dz))
    return Pad(stakes, tuple(triangles), (min(xs), min(zs), max(xs), max(zs)),
               abs(area), (min(slopes), max(slopes)))


def sample_grid(pad, ground):
    left, top, right, bottom = pad.bounds
    width, height = right-left, bottom-top
    step = max(.25, max(width, height) / 40)
    cols, rows = ceil(width / step), ceil(height / step)
    samples = []
    for row in range(rows):
        for col in range(cols):
            x = left + (col+.5) * width / cols
            z = top + (row+.5) * height / rows
            target = pad.target(x, z)
            if target is not None:
                samples.append((x, z, ground.height(x, z), target))
    return samples
