"""
ASCII rendering of a single nucleosome from a parametric 3D model.

Model (lengths in nm):
  * DNA: a tube of radius DNA_R whose centerline is a left-handed superhelix
    of radius R and pitch P making TURNS turns about the z axis, with the dyad
    on +x, continued at both ends by straight linkers along the tangent.
  * Base pairs: rungs across the tube every RUNG nm of arc length.
  * Histone octamer: a cylinder of radius CORE_R and height CORE_H on z.

The model is projected orthographically. Hidden lines are removed against a
sub-character depth buffer, and the visible tube outline is traced with the
ASCII character that best matches its direction in each cell it crosses.
"""

import argparse
import itertools
import math
from collections.abc import Iterator

type Point3 = tuple[float, float, float]
"""
A point of the model in nm, as ``(x, y, z)``.
"""

type Point2 = tuple[float, float]
"""
A point on the page, as ``(across, down)``.
"""

R = 4.18
"""
Radius of the DNA superhelix in nm (Luger et al.

1997).
"""

P = 2.39
"""
Pitch of the DNA superhelix in nm.
"""

TURNS = 1.65
"""
How many times the DNA goes around the histone octamer.
"""

DNA_R = 1.0
"""
Radius of B-DNA in nm.
"""

CORE_R = 2.7
"""
Radius of the histone octamer in nm, drawn a little small.
"""

CORE_H = 4.6
"""
Height of the histone octamer in nm, drawn a little small.
"""

SUB = 4
"""
Depth-buffer pixels per character column.
"""

TOL = 0.8
"""
How many nm behind a surface a line may be and still count as visible.
"""


def rot(v: Point3, tilt: float, spin: float) -> Point3:
    """
    Spin about z (in the nucleosome's plane), then tilt about x.
    """
    x, y, z = v
    c, s = math.cos(spin), math.sin(spin)
    x, y = c * x - s * y, s * x + c * y
    c, s = math.cos(tilt), math.sin(tilt)
    return (x, c * y - s * z, s * y + c * z)


def centerline(linker: float, ds: float) -> Iterator[Point3]:
    """
    Points along the DNA axis, linker to linker.
    """
    k = P / (2 * math.pi)
    speed = math.hypot(R, k)
    half = TURNS * math.pi
    wrapped = 2 * half * speed
    for i in range(int((wrapped + 2 * linker) / ds) + 1):
        s = -linker + i * ds
        th = -half + min(max(s, 0.0), wrapped) / speed
        c, sn = math.cos(th), math.sin(th)
        over = s if s < 0 else max(s - wrapped, 0.0)
        yield (
            R * c - over * R * sn / speed,
            -R * sn - over * R * c / speed,
            k * th + over * k / speed,
        )


def render(  # noqa: C901
    cols: int,
    tilt: float,
    spin: float,
    linker: float,
    aspect: float = 2.0,
    rung: float = 0.0,
    core: str = ".",
    margin: int = 1,
) -> str:
    """
    Draw the nucleosome as text, ``cols`` characters wide.

    ``tilt`` and ``spin`` are in radians and ``linker`` and ``rung`` in nm. ``aspect``
    is the height of a character cell over its width, which keeps circles round. A
    ``rung`` of 0 or an empty ``core`` leaves that part out.
    """
    extent = R + DNA_R + linker
    scale = (cols - 2 * margin) / (2 * extent)  # columns per nm
    px = 1 / (scale * SUB)  # nm per depth-buffer pixel
    line = [rot(p, tilt, spin) for p in centerline(linker, px * 0.5)]

    def to_px(x: float, y: float) -> Point2:
        return (x + extent) / px + margin * SUB, (extent - y) / px + margin * SUB

    # --- depth buffer of the opaque bodies -------------------------------
    depth: dict[tuple[int, int], tuple[float, str]] = {}

    def splat(x: float, y: float, z: float, kind: str, rad: float) -> None:
        cx, cy = to_px(x, y)
        n = int(rad / px) + 1
        for j in range(int(cy) - n, int(cy) + n + 1):
            for i in range(int(cx) - n, int(cx) + n + 1):
                inside = (i + 0.5 - cx) ** 2 + (j + 0.5 - cy) ** 2 <= (rad / px) ** 2
                if inside and ((i, j) not in depth or z > depth[i, j][0]):
                    depth[i, j] = (z, kind)

    for x, y, z in line[::2]:
        splat(x, y, z, "dna", DNA_R * 0.92)
    if core:
        step = px * 0.7
        for a in range(int(2 * math.pi * CORE_R / step)):
            c, s = math.cos(a * step / CORE_R), math.sin(a * step / CORE_R)
            for j in range(int(CORE_H / step) + 1):
                splat(
                    *rot((CORE_R * c, CORE_R * s, -CORE_H / 2 + j * step), tilt, spin),
                    "core",
                    px,
                )
        m = int(CORE_R / step)
        for i in range(-m, m + 1):
            for j in range(-m, m + 1):
                if (i * i + j * j) * step * step <= CORE_R**2:
                    splat(
                        *rot((i * step, j * step, CORE_H / 2), tilt, spin), "core", px
                    )

    def visible(x: float, y: float, z: float) -> bool:
        cx, cy = to_px(x, y)
        d = depth.get((int(cx), int(cy)))
        return d is None or z >= d[0] - TOL

    # --- visible strokes: two tube outlines, plus rungs --------------------
    strokes: list[
        list[Point2]
    ] = []  # lists of (col, row) in fractional character coordinates

    def add_stroke(points: list[Point3]) -> None:
        run: list[Point2] = []
        for x, y, z in points:
            if visible(x, y, z):
                cx, cy = to_px(x, y)
                run.append((cx / SUB, cy / SUB / aspect))
            elif run:
                strokes.append(run)
                run = []
        if run:
            strokes.append(run)

    normals: list[Point2] = []
    for i in range(len(line)):
        before, after = line[max(i - 1, 0)], line[min(i + 1, len(line) - 1)]
        tx, ty = after[0] - before[0], after[1] - before[1]
        n = math.hypot(tx, ty) or 1.0
        normals.append((-ty / n, tx / n))
    for side in (1, -1):
        add_stroke(
            [
                (x + side * DNA_R * nx, y + side * DNA_R * ny, z)
                for (x, y, z), (nx, ny) in zip(line, normals, strict=True)
            ]
        )
    if rung:
        every = max(int(rung / (px * 0.5)), 1)
        for (x, y, z), (nx, ny) in list(zip(line, normals, strict=True))[
            every // 2 :: every
        ]:
            add_stroke(
                [
                    (
                        x + t / 10 * 0.7 * DNA_R * nx,
                        y + t / 10 * 0.7 * DNA_R * ny,
                        z + 0.01,
                    )
                    for t in range(-10, 11)
                ]
            )

    # --- strokes to characters ---------------------------------------------
    # One character per row for steep strokes and one per column for shallow
    # ones, placed where the stroke crosses the row's / column's midline.
    grid: dict[tuple[int, int], str] = {}
    for run in strokes:
        for (c0, r0), (c1, r1) in itertools.pairwise(run):
            dc, dr = c1 - c0, r1 - r0
            if abs(dr) >= abs(dc) * 0.9:  # steep in cell space
                if math.floor(r0 - 0.5) != math.floor(r1 - 0.5):
                    slope = dc / dr if dr else 0.0
                    ch = "|" if abs(slope) < 0.5 else ("\\" if slope > 0 else "/")
                    grid[int(max(r0, r1)), int(c0)] = ch
            elif math.floor(c0 - 0.5) != math.floor(c1 - 0.5):
                slope = dr / dc
                col, row, frac = int(max(c0, c1)), int(r0), r0 - int(r0)
                if abs(slope) > 0.5:
                    grid[row, col] = "\\" if slope > 0 else "/"
                elif frac < 0.25:
                    grid.setdefault((row - 1, col), "_")
                elif frac > 0.75:
                    grid.setdefault((row, col), "_")
                else:
                    grid[row, col] = "-"

    rows = int(2 * extent * scale / aspect) + 2 * margin + 1
    out: list[str] = []
    for r in range(rows):
        chars: list[str] = []
        for column in range(cols):
            cell = grid.get((r, column))
            if cell is None:
                d = depth.get((column * SUB + SUB // 2, int((r + 0.5) * SUB * aspect)))
                on_core = d is not None and d[1] == "core" and (r + column) % 2 == 0
                cell = core if on_core else " "
            chars.append(cell)
        out.append("".join(chars).rstrip())
    while out and not out[0]:
        out.pop(0)
    while out and not out[-1]:
        out.pop()
    return "\n".join(out)


def main() -> None:
    """
    Print one nucleosome, as the ``ascii-nucleosome`` command.
    """
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cols", type=int, default=64)
    ap.add_argument("--tilt", type=float, default=35, help="degrees away from face-on")
    ap.add_argument(
        "--spin",
        type=float,
        default=0,
        help="degrees, rotation in the nucleosome plane",
    )
    ap.add_argument(
        "--linker", type=float, default=4.0, help="nm of straight DNA at each end"
    )
    ap.add_argument(
        "--aspect", type=float, default=2.0, help="character cell height / width"
    )
    ap.add_argument(
        "--rung",
        type=float,
        default=0.0,
        help="nm between base-pair rungs (0 for none)",
    )
    ap.add_argument("--core", default=".", help="histone fill character ('' for none)")
    a = ap.parse_args()
    print(
        render(
            a.cols,
            math.radians(a.tilt),
            math.radians(a.spin),
            a.linker,
            a.aspect,
            a.rung,
            a.core,
        )
    )
