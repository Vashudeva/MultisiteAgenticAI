"""Settings, folder rules and product registry for one site at a time.

A process works for ONE site. The site is chosen before the package is imported:
  * MSAI_SITE=<site>        -> sites/<site>/settings.toml (msai.cmd sets it from its first argument)
  * MSAI_SETTINGS=<file>    -> any settings file (tests, comparison runs)
  * KALI_SETTINGS=<file>    -> accepted for compatibility with the Kali Gandaki agent
The shared file msai.toml (repository root) holds what all sites have in common ([web], [llm],
[ollama], [sites]); a site's settings.toml can override any of its keys.

Folders
  * MSAI_ROOT  - the server folder that holds everything (G:\\InSAR\\MultisiteAgenticAI); default:
                 the folder that contains this repository. Relative work paths are resolved against it.
  * data_root  - the site's SARscape products, opened read-only (may lie outside MSAI_ROOT).
  * work_root  - the only place the agent writes (cache, outputs, temporary files), inside MSAI_ROOT.
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]          # repository root
SITES_DIR = PROJECT_DIR / "sites"
SHARED_SETTINGS = PROJECT_DIR / "msai.toml"


class FolderRuleError(RuntimeError):
    """Raised when code tries to write outside work_root."""


class SiteNotChosen(RuntimeError):
    """No site was selected (MSAI_SITE / MSAI_SETTINGS)."""


def msai_root() -> Path:
    value = os.environ.get("MSAI_ROOT", "").strip()
    return Path(value) if value else PROJECT_DIR.parent


def available_sites() -> list[str]:
    return sorted(p.parent.name for p in SITES_DIR.glob("*/settings.toml"))


@dataclass(frozen=True)
class Product:
    key: str
    path: Path
    kind: str                       # los | vertical | east
    label: str
    elevation_field: str
    mask: str | None
    expected_points: int | None
    shift_deg: tuple[float, float] = (0.0, 0.0)
    words: str = ""                 # regular expression that names this product in a question
    spoken: str = ""                # how people call it, for the planner prompt (e.g. "E-SBAS")
    geometry: str = ""              # ascending | descending (line of sight), "" for derived components
    method: str = ""                # PS, E-SBAS, SBAS, HyP3+MintPy ...
    velocity_field: str = "velocity"
    coherence_field: str = "coherence"
    optional: bool = False
    note: str = ""
    searched: tuple[str, ...] = field(default_factory=tuple)   # where the file was looked for

    @property
    def is_los(self) -> bool:
        return self.kind == "los"

    @property
    def found(self) -> bool:
        return self.path.is_file()


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _resolve(base: Path, value: str) -> Path:
    p = Path(str(value).replace("\\", os.sep) if os.sep == "/" else str(value))
    return p if p.is_absolute() or _is_windows_abs(str(value)) else base / p


def _is_windows_abs(value: str) -> bool:
    return len(value) > 2 and value[1] == ":" and value[2] in "\\/"


def _find(data_root: Path, patterns: list[str]) -> list[Path]:
    """Files matching the first glob pattern that matches anything (case-insensitive on Windows);
    among its matches the shortest path wins."""
    root = glob.escape(str(data_root).replace("\\", "/"))       # folder names may contain [ ] or commas
    for pat in patterns:
        pat = str(pat).replace("\\", "/")
        full = pat if (Path(pat).is_absolute() or _is_windows_abs(pat)) else root + "/" + pat
        hits = {Path(h).resolve() for h in glob.glob(full, recursive=True) if Path(h).is_file()}
        if hits:
            return sorted(hits, key=lambda p: (len(p.parts), str(p).lower()))
    return []


class Settings:
    def __init__(self, raw: dict, source: Path):
        self.raw = raw
        self.source = source
        base = source.parent
        root = msai_root()
        paths = raw["paths"]
        self.site_key = str(raw.get("site", {}).get("key") or base.name)
        self.data_root = _resolve(root, paths["data_root"])
        self.work_root = _resolve(root, paths.get("work_root", f"work/{self.site_key}"))
        self.sites_file = _resolve(base, paths.get("sites", "sites.geojson"))
        self.masks_file = _resolve(base, paths.get("masks", "masks.geojson"))
        self.all_products: dict[str, Product] = {}
        for key, p in raw.get("products", {}).items():
            if p.get("enabled", True) is False:
                continue
            searched = []
            path = _resolve(self.data_root, p["file"]) if p.get("file") else None
            if path is not None:
                searched.append(str(path))
            if (path is None or not path.is_file()) and p.get("find"):
                pats = [p["find"]] if isinstance(p["find"], str) else list(p["find"])
                searched += [f"search: {x}" for x in pats]
                hits = _find(self.data_root, pats)
                if hits:
                    path = hits[0]
            kind = p.get("kind", "los")
            self.all_products[key] = Product(
                key=key, path=path or self.data_root / "NOT_FOUND",
                kind=kind, label=p.get("label", key),
                elevation_field=p.get("elevation_field", "Z"),
                mask=p.get("mask") or None,
                expected_points=p.get("expected_points") or None,
                shift_deg=tuple(float(v) for v in p.get("shift_deg", (0.0, 0.0))),
                words=p.get("words", ""), spoken=p.get("spoken", ""), geometry=p.get("geometry", key if key in ("ascending", "descending") else ""),
                method=p.get("method", ""), velocity_field=p.get("velocity_field", "velocity"),
                coherence_field=p.get("coherence_field", "coherence"),
                optional=bool(p.get("optional", False)), note=p.get("note", ""), searched=tuple(searched))
        # Optional products whose file is absent are left out (e.g. open-source results not produced yet).
        self.products: dict[str, Product] = {k: v for k, v in self.all_products.items()
                                             if v.found or not v.optional}
        self.site = raw.get("site", {})
        self.screening = raw.get("screening", {})
        self.elevation = raw.get("elevation_check", {})
        self.zones = raw.get("zones", {})
        self.llm = raw.get("llm", {})

    # ------------------------------------------------------------------ site wording
    @property
    def name(self) -> str:
        return self.site.get("name", self.site_key)

    @property
    def reference_name(self) -> str:
        """What the reference point stands for in sentences ('the headworks', 'the dam')."""
        return self.site.get("reference_name", "the reference point")

    @property
    def reference_slug(self) -> str:
        """Prefix of result keys about the reference area (Kali Gandaki: 'headworks')."""
        return self.site.get("reference_slug", "reference_area")

    @property
    def reference_radius_m(self) -> float:
        return float(self.site.get("reference_radius_m", self.site.get("headworks_radius_m", 250)))

    # ------------------------------------------------------------------ folders
    @property
    def cache_dir(self) -> Path:
        return self.work_root / "cache"

    @property
    def output_dir(self) -> Path:
        return self.work_root / "outputs"

    def writable(self, path: Path | str) -> Path:
        """Return an absolute path after checking that it lies inside work_root."""
        p = Path(path).resolve()
        root = self.work_root.resolve()
        if p != root and root not in p.parents:
            raise FolderRuleError(f"Refusing to write outside {root}: {p}")
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def out(self, *parts: str) -> Path:
        return self.writable(self.output_dir.joinpath(*parts))

    def cache(self, *parts: str) -> Path:
        return self.writable(self.cache_dir.joinpath(*parts))

    def relative(self, path: Path | str) -> str:
        """Path relative to work_root, for messages and reports."""
        p = Path(path)
        try:
            return str(p.resolve().relative_to(self.work_root.resolve()))
        except ValueError:
            return p.name

    # ------------------------------------------------------------------ helpers
    def product(self, key: str) -> Product:
        if key not in self.products:
            raise KeyError(f"Unknown dataset '{key}'. Known: {', '.join(self.products)}")
        return self.products[key]

    def section_hash(self, *sections: str) -> str:
        """Short hash of settings sections, used to invalidate the cache."""
        blob = json.dumps({s: self.raw.get(s, {}) for s in sections}, sort_keys=True)
        return hashlib.sha1(blob.encode()).hexdigest()[:10]


def settings_path() -> Path:
    for var in ("MSAI_SETTINGS", "KALI_SETTINGS"):
        if os.environ.get(var):
            return Path(os.environ[var]).resolve()
    site = os.environ.get("MSAI_SITE", "").strip().lower()
    if not site:
        raise SiteNotChosen("Choose a site first: msai <site> <command>   (sites: "
                            + ", ".join(available_sites()) + ")")
    path = SITES_DIR / site / "settings.toml"
    if not path.is_file():
        raise SiteNotChosen(f"Unknown site '{site}'. Sites: {', '.join(available_sites())}")
    return path


def shared() -> dict:
    if SHARED_SETTINGS.is_file():
        with open(SHARED_SETTINGS, "rb") as fh:
            return tomllib.load(fh)
    return {}


def load_settings(path: Path) -> Settings:
    with open(path, "rb") as fh:
        raw = tomllib.load(fh)
    return Settings(_merge(shared(), raw), path)


def site_settings(site: str) -> Settings:
    """Settings of another site, without changing the site of this process (used by the supervisor)."""
    return load_settings(SITES_DIR / site / "settings.toml")


@lru_cache(maxsize=1)
def settings() -> Settings:
    return load_settings(settings_path())


def keep_files_in_work_root() -> None:
    """Point temporary, matplotlib and PROJ folders into work_root.

    Called once at import of the package, before matplotlib or pyproj are imported.
    Existing environment values are kept only if they already lie in work_root.
    Without a chosen site (e.g. 'msai web' for all sites) nothing is changed here.
    """
    try:
        s = settings()
    except SiteNotChosen:
        return
    root = s.work_root
    wanted = {
        "TEMP": root / "tmp",
        "TMP": root / "tmp",
        "MPLCONFIGDIR": root / "env" / "matplotlib",
        "PROJ_USER_WRITABLE_DIRECTORY": root / "env" / "proj",
    }
    for name, folder in wanted.items():
        current = os.environ.get(name)
        if current and _inside(Path(current), root):
            continue
        folder.mkdir(parents=True, exist_ok=True)
        os.environ[name] = str(folder)
    import tempfile
    tempfile.tempdir = os.environ["TEMP"]


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False
