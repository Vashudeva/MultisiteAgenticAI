"""List the SARscape (and open-source) point products under a site's data_root.

Only file headers are read (a shapefile's .dbf header, a GeoPackage's layer info), so a large
folder is scanned in seconds. For each product: points, dates, first and last date, and whether
settings.toml uses it. Use it to correct [products] when the server's folder names differ.
"""
from __future__ import annotations

import re
import struct
from pathlib import Path

from .config import settings

DATE = re.compile(r"D_(\d{8})$")


def dbf_header(path: Path) -> tuple[int, list[str]]:
    with open(path, "rb") as fh:
        head = fh.read(32)
        n = struct.unpack("<I", head[4:8])[0]
        hlen = struct.unpack("<H", head[8:10])[0]
        raw = fh.read(max(0, hlen - 32))
    names = []
    for k in range(0, len(raw), 32):
        if raw[k:k + 1] in (b"\r", b""):
            break
        names.append(raw[k:k + 11].split(b"\x00")[0].decode("latin-1").strip())
    return n, names


def gpkg_header(path: Path) -> tuple[int, list[str]]:
    import pyogrio
    info = pyogrio.read_info(path)
    return int(info["features"]), list(info["fields"])


def scan(root: Path) -> list[dict]:
    rows = []
    files = list(root.rglob("*.dbf")) + list(root.rglob("*.gpkg"))
    for f in sorted(files, key=lambda p: str(p).lower()):
        try:
            if f.suffix.lower() == ".dbf":
                if not f.with_suffix(".shp").is_file():
                    continue
                n, names = dbf_header(f)
                product = f.with_suffix(".shp")
            else:
                n, names = gpkg_header(f)
                product = f
        except Exception:                                   # noqa: BLE001
            continue
        dates = sorted(m.group(1) for m in (DATE.match(x) for x in names) if m)
        if len(dates) < 3:
            continue
        low = {x.lower() for x in names}
        rows.append({"file": product, "points": n, "dates": len(dates), "first": dates[0], "last": dates[-1],
                     "lonlat": "lon" in low and "lat" in low, "velocity": "velocity" in low,
                     "prj": product.suffix.lower() == ".gpkg" or product.with_suffix(".prj").is_file()})
    return rows


def main(show_all: bool = False) -> None:
    s = settings()
    root = s.data_root
    print(f"site {s.site_key}: scanning {root}")
    if not root.is_dir():
        raise SystemExit("data_root not found; correct [paths] data_root in " + str(s.source))
    used = {p.path.resolve(): k for k, p in s.all_products.items() if p.path.is_file()}
    rows = scan(root)
    missing = [k for k, p in s.all_products.items() if not p.path.is_file() and not p.optional]
    print(f"{len(rows)} point products with D_YYYYMMDD fields\n")
    for r in rows:
        key = used.get(r["file"].resolve(), "")
        if not show_all and not key and len(rows) > 40 and not missing:
            continue
        rel = r["file"].relative_to(root) if r["file"].is_relative_to(root) else r["file"]
        flags = ", ".join(x for x, ok in (("no .prj", not r["prj"]), ("no lon/lat fields", not r["lonlat"]),
                                          ("no velocity field", not r["velocity"])) if ok)
        print(f"{('-> ' + key) if key else '':<16}{r['points']:>8} pts {r['dates']:>4} dates "
              f"{r['first']}..{r['last']}  {rel}" + (f"   [{flags}]" if flags else ""))
    if missing:
        print(f"\nNot found yet: {', '.join(missing)}. Put the right path in settings.toml, e.g.")
        print(f"  [products.{missing[0]}]\n  file = '<path relative to data_root, as listed above>'")
    if len(rows) > 40 and not show_all and not missing:
        print("\n(only products used by settings.toml are listed; add --all to see every product)")
