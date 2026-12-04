"""Build sites/cancano/sites.geojson and sites/indirasagar/sites.geojson from the QGIS layers of the
case studies (run once; the results are in the repository, so the server does not need this script).

    python tools/build_registers.py --cancano <Cancano Qmap\\Outputs folder> --indirasagar <Indirasagar Qgis folder>

Cancano: dam footprints = convex hull of the PS points clipped to each dam (ascending + descending,
QGIS clips ASC/DSC_PS55_*) together with the digitised crest line, buffered by 10 m.
Indirasagar: the digitised outlines (Qgis/AOI/*freeline.shp) and five bridge zones Z1-Z5, cut from the
bridge outline across its axis halfway between the chainages of the zone points
(Bridge_Temperature_Analysis/JagMurti_Bridge_PS_Structural_Zones.shp).
Edit the results in QGIS if you prefer other outlines (keep the properties name, label, kind, group,
aliases, note) and save them as GeoJSON in WGS84.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pyogrio
import shapely
from pyproj import Transformer

HERE = Path(__file__).resolve().parents[1]


def _read(path):
    g = pyogrio.read_dataframe(path)
    if g.crs is None:
        g = g.set_crs(4326)
    return g.to_crs(4326)


def _metric(epsg):
    fwd = Transformer.from_crs(4326, epsg, always_xy=True)
    inv = Transformer.from_crs(epsg, 4326, always_xy=True)
    to_m = lambda g: shapely.transform(g, lambda c: np.column_stack(fwd.transform(c[:, 0], c[:, 1])))
    to_d = lambda g: shapely.transform(g, lambda c: np.column_stack(inv.transform(c[:, 0], c[:, 1])))
    return to_m, to_d


def _feature(geom, name, label, kind, group="", aliases=(), note=""):
    geom = shapely.set_precision(geom, 1e-7)
    return {"type": "Feature", "geometry": json.loads(shapely.to_geojson(geom)),
            "properties": {"name": name, "label": label, "kind": kind, "group": group,
                           "aliases": json.dumps(list(aliases)), "note": note}}


def cancano(folder: Path) -> dict:
    to_m, to_d = _metric(32632)
    q = folder / "Qmap"
    crest = _read(folder / "HTT and HST" / "DamCrestline.shp").geometry.iloc[0]
    feats = []
    for stem, name, label, aliases in (
            ("CanII.qgz", "Cancano II dam", "Cancano II dam (Cancano reservoir)",
             ["cancano ii", "cancano 2", "cancano dam", "cancano"]),
            ("SanGiacomo", "San Giacomo dam", "San Giacomo dam (San Giacomo reservoir)",
             ["san giacomo", "giacomo dam", "s. giacomo"])):
        pts = [_read(q / f"{t}_PS55_{stem}.shp").geometry for t in ("ASC", "DSC")]
        hull = shapely.MultiPoint([p for s in pts for p in s]).convex_hull
        parts = [to_m(hull)]
        if stem.startswith("CanII"):
            parts.append(to_m(crest).buffer(15))
        geom = to_d(shapely.unary_union(parts).convex_hull.buffer(10))
        feats.append(_feature(geom, name, label, "dam", "dams", aliases,
                              "Footprint from the PS points clipped to the dam (55% threshold, both tracks), "
                              "buffered by 10 m."))
    study = _read(q / "studyarea.shp").geometry.iloc[0]
    feats.append(_feature(study, "study area", "Study area of the Cancano / San Giacomo analysis", "area", "",
                          ["whole study area"]))
    return {"type": "FeatureCollection", "name": "cancano_sites", "features": feats}


def indirasagar(folder: Path) -> dict:
    to_m, to_d = _metric(32643)
    aoi = folder / "AOI"
    feats = []
    outlines = {}
    for stem, name, label, kind, aliases in (
            ("damwallfreeline", "dam wall", "Indira Sagar dam wall", "dam",
             ["dam", "indira sagar dam", "indirasagar dam", "main dam"]),
            ("bridgefreeline", "bridge", "Jagmurti bridge", "bridge",
             ["jagmurti bridge", "jag murti bridge", "the bridge"]),
            ("powerhousefreeline", "powerhouse", "Powerhouse", "powerhouse", ["power house"]),
            ("powerstationfreeline", "power station", "Power station area", "plant",
             ["powerstation", "power station area"])):
        g = _read(aoi / f"{stem}.shp").geometry.iloc[0]
        outlines[name] = g
        feats.append(_feature(g, name, label, kind, "structures", aliases, "Outline digitised in QGIS (AOI)."))
    # bridge zones Z1..Z5
    z = _read(folder / "Bridge_Temperature_Analysis" / "JagMurti_Bridge_PS_Structural_Zones.shp")
    xy = np.array([to_m(p).coords[0] for p in z.geometry])
    c0 = xy.mean(0)
    u = np.linalg.svd(xy - c0)[2][0]                       # bridge axis
    s = (xy - c0) @ u
    chain = z["Chain_m"].to_numpy(float)
    b, a = np.polyfit(s, chain, 1)                          # chain = a + b s
    if b < 0:
        u, s, b = -u, -s, -b
        a = np.polyfit(s, chain, 1)[1]
    ranges = z.groupby("Zone")["Chain_m"].agg(["min", "max"]).sort_values("min")
    cuts = [-1e4] + [(ranges["max"].iloc[k] + ranges["min"].iloc[k + 1]) / 2 for k in range(len(ranges) - 1)] + [1e4]
    v = np.array([-u[1], u[0]])
    bridge_m = to_m(outlines["bridge"])
    for k, zone in enumerate(ranges.index):
        s0, s1 = ((cuts[k] - a) / b, (cuts[k + 1] - a) / b)
        rect = shapely.Polygon([c0 + u * s0 - v * 500, c0 + u * s1 - v * 500, c0 + u * s1 + v * 500, c0 + u * s0 + v * 500])
        piece = bridge_m.intersection(rect)
        n = int((z["Zone"] == zone).sum())
        number = zone.lstrip("Zz")
        feats.append(_feature(to_d(piece), f"bridge zone {zone}", f"Bridge zone {zone} (chainage "
                              f"{ranges['min'][zone]:.0f}-{ranges['max'][zone]:.0f} m)",
                              "zone", "bridge", [zone.lower(), f"zone {zone.lower()}", f"bridge zone {number}"],
                              f"Cut from the bridge outline halfway between the chainages of the zone points ({n} PS points in the zone layer)."))
    return {"type": "FeatureCollection", "name": "indirasagar_sites", "features": feats}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cancano", type=Path)
    ap.add_argument("--indirasagar", type=Path)
    a = ap.parse_args()
    if a.cancano:
        (HERE / "sites" / "cancano" / "sites.geojson").write_text(json.dumps(cancano(a.cancano), indent=1))
    if a.indirasagar:
        (HERE / "sites" / "indirasagar" / "sites.geojson").write_text(json.dumps(indirasagar(a.indirasagar), indent=1))


if __name__ == "__main__":
    main()
