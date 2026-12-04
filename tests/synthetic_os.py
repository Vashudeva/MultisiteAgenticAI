"""Synthetic open-source (HyP3 + MintPy) point products for the ENVI vs HyP3 comparison test.

Run after tests/make_synthetic.py. For every [products.os_*] of each synthetic site it takes the
SARscape product of the same kind and geometry, keeps 70% of its points, moves them by up to 10 m,
adds noise and a reference offset, and writes a GeoPackage in the HyP3 point format (velocity,
coherence or tcoh, Z / h / height, D_YYYYMMDD). Paths outside the test folder (Kali Gandaki's
G:\\InSAR\\Kaligandaki\\Langgraph) are pointed into it. Nothing here is a measurement.

    python tests/synthetic_os.py /tmp/msai_test
    export MSAI_ROOT=/tmp/msai_test/root
    MSAI_SETTINGS=/tmp/msai_test/settings/cancano/settings.toml python -m msai_agent compare
"""
from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
rng = np.random.default_rng(7)


def main(out: Path) -> None:
    import geopandas as gpd
    import pyogrio
    for cfg in sorted((out / "settings").glob("*/settings.toml")):
        text = cfg.read_text()
        raw = tomllib.loads(text)
        from msai_agent.config import load_settings
        found = load_settings(cfg).all_products          # the files msai itself would read
        prods = raw["products"]
        for key, p in prods.items():
            if not key.startswith("os_"):
                continue
            target = p["file"].replace("\\", "/")
            if not target.startswith(str(out)):
                new = (out / "root" / "work" / cfg.parent.name / "hyp3_reference" / Path(target).name).as_posix()
                text = text.replace(f"file = '{p['file']}'", f"file = '{new}'")
                target = new
            kind, geom = p.get("kind", "los"), p.get("geometry", "")
            src = next((v for k, v in prods.items() if not k.startswith("os_") and v.get("kind", "los") == kind
                        and (kind != "los" or v.get("geometry", k) == geom)), None)
            if src is None:
                continue
            src_key = next(k for k, v in prods.items() if v is src)
            fr = pyogrio.read_dataframe(found[src_key].path)
            if fr.crs is None:
                fr = fr.set_crs("EPSG:4326")
            fr = fr.to_crs("EPSG:4326")
            fr = fr.iloc[np.sort(rng.choice(len(fr), int(0.7 * len(fr)), replace=False))].reset_index(drop=True)
            dcols = sorted(c for c in fr.columns if re.fullmatch(r"D_\d{8}", c))
            D = fr[dcols].apply(pd.to_numeric, errors="coerce").to_numpy(float)
            t = (pd.to_datetime([c[2:] for c in dcols]) - pd.Timestamp(dcols[0][2:])).days.to_numpy() / 365.25
            D = D + 0.8 * t[None, :] + rng.normal(0, 1.5, D.shape)          # reference offset + noise
            D -= D[:, [0]]
            vel = np.polyfit(t, np.nan_to_num(D.T), 1)[0]
            lon = fr.geometry.x.to_numpy() + rng.uniform(-1e-4, 1e-4, len(fr))
            lat = fr.geometry.y.to_numpy() + rng.uniform(-1e-4, 1e-4, len(fr))
            elev = None
            for c in ("Z", "h", "DEM", "height"):
                hit = [x for x in fr.columns if x.lower() == c.lower()]
                if hit:
                    elev = pd.to_numeric(fr[hit[0]], errors="coerce").to_numpy(float)
                    break
            df = pd.DataFrame({"velocity": np.round(vel, 3), p.get("coherence_field", "coherence"):
                               np.round(rng.uniform(0.7, 1.0, len(fr)), 3),
                               p.get("elevation_field", "Z"): elev, "lon": lon, "lat": lat})
            df = pd.concat([df, pd.DataFrame(np.round(D, 2), columns=dcols)], axis=1)
            path = Path(target)
            path.parent.mkdir(parents=True, exist_ok=True)
            gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(lon, lat), crs="EPSG:4326").to_file(path, driver="GPKG")
            print(f"{cfg.parent.name}: {key} <- {src_key} ({len(df)} points) -> {path}")
        cfg.write_text(text)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
