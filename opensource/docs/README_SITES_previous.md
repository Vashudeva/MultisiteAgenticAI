# Open-source InSAR (ASF HyP3 + MintPy) for other case sites: Cancano and Indirasagar

The same chain and the same analyses as for Kali Gandaki, for any site whose SARscape processing is on
the server. One code clone serves all sites; each site gets its own configuration
(`sites\<site>\config_hyp3.toml`), its own work and result folders, and its own HyP3 job names.

```
SARscape folders of the site ──► kgs new-site ──► sites\<site>\config_hyp3.toml
   (CG_report.txt, mean_geo,        (tracks, dates, sub-swath, window, SARscape reference, products)
    point shapefiles, Ref_GCP)
ASF HyP3 (burst interferograms, 5x1 looks ~20 m) ──► download + clip ──► hyp3-diagnose ──► MintPy
──► tcoh-stats (with noise null) ──► masktest ──► sarscape-stats ──► points ──► report_<site>.md
```

Assumed folders (change them in the commands if yours differ):

| | Cancano | Indirasagar |
|---|---|---|
| SARscape processing (read only) | `G:\InSAR\Cancano\Sarscape` | `G:\InSAR\Indirasagar\Sarscape` |
| Open-source work and results | `G:\InSAR\Cancano\Langgraph` | `G:\InSAR\Indirasagar\Langgraph` |
| Code (existing clone) | `G:\InSAR\Kaligandaki\Langgraph\insar-hydro-agent-OpenSource` | same |
| Python environment (reused) | `G:\InSAR\Kaligandaki\Langgraph\envs\kali-hyp3` | same |
| Earthdata token (shared) | `G:\InSAR\Kaligandaki\Langgraph\opensource_work\env` | same |

All commands below are typed in **PowerShell** on GEOK_Lab1.

---

## Step 1 — Get the new code onto the server

The update adds `kgs.cmd`, `README_SITES.md`, `kgproc\sites.py`, `kgproc\diagnostics.py`, `kgproc\noise.py`,
`tests\selftest_site.py` and changes `kg.cmd`, `setup_windows.cmd`, `.gitignore` and six files in `kgproc\`.

1. On GitHub (browser), open the repository
   `Vashudeva/Agentic-AI-for-River-Basin-with-Hydropower-ASF-HyP3-MintPy-on-the-server-` →
   **Add file → Upload files**, drag in the *contents* of the unzipped update folder (the folders
   `kgproc`, `tests` and the files at the top level), commit to `main`.
2. On the server, keep your Kali Gandaki configuration and set aside the local patches (the new code
   contains them), then pull:

```powershell
cd G:\InSAR\Kaligandaki\Langgraph\insar-hydro-agent-OpenSource
$env:GIT_CONFIG_GLOBAL = "G:\InSAR\Kaligandaki\Langgraph\work\env\gitconfig"
Copy-Item config_hyp3.toml ..\opensource_work\config_hyp3_kaligandaki_backup.toml
git stash
git pull
Copy-Item ..\opensource_work\config_hyp3_kaligandaki_backup.toml config_hyp3.toml -Force
git status
```

`git status` should list only `config_hyp3.toml` as modified. Kali Gandaki keeps working with `.\kg ...` as before.

## Step 2 — Check the Python environment and the token

```powershell
.\kgs.cmd
```

prints the usage line if the environment `G:\InSAR\Kaligandaki\Langgraph\envs\kali-hyp3` is found. If you
prefer a separate environment for a site: `.\setup_windows.cmd G:\InSAR\Cancano\Langgraph`, then
`$env:KGENV = "G:\InSAR\Cancano\Langgraph\envs\kali-hyp3"` before every `kgs` command.

The Earthdata token stored on 21 Nov 2026 is valid for 60 days. If `check` (step 4) says it is missing or
HyP3 refuses it, store a new one exactly as in the runbook (clipboard + `KG_TOK` + `set_token`), passing the
site configuration, e.g. `load('sites/cancano/config_hyp3.toml')`.

## Step 3 — Find the SARscape folders and create the site configurations

```powershell
Get-ChildItem G:\InSAR\Cancano, G:\InSAR\Indirasagar -Recurse -Filter CG_report.txt -ErrorAction SilentlyContinue | Select-Object FullName
```

Use the folder above the track folders as `--sarscape-root`. `--site-lonlat` is the structure of interest
(longitude latitude, decimal degrees; e.g. the dam crest you used in the paper) — it is used for local
statistics and to choose the MintPy reference pixel nearby.

```powershell
New-Item -ItemType Directory -Force G:\InSAR\Cancano\Langgraph, G:\InSAR\Indirasagar\Langgraph | Out-Null

.\kgs.cmd new-site --name cancano --sarscape-root G:\InSAR\Cancano\Sarscape `
    --site-root G:\InSAR\Cancano\Langgraph `
    --env-dir G:\InSAR\Kaligandaki\Langgraph\opensource_work\env `
    --site-lonlat <LON> <LAT>

.\kgs.cmd new-site --name indirasagar --sarscape-root G:\InSAR\Indirasagar\Sarscape `
    --site-root G:\InSAR\Indirasagar\Langgraph `
    --env-dir G:\InSAR\Kaligandaki\Langgraph\opensource_work\env `
    --site-lonlat <LON> <LAT>
```

Each command prints, per pass, the track, sub-swath, number of dates, reference date, analysis window,
SARscape point product and reference point, and writes `sites\<site>\config_hyp3.toml`. Check them:

```powershell
notepad sites\cancano\config_hyp3.toml
```

* If a pass has several SARscape processings (e.g. PS and E-SBAS), the one with a point product and most
  dates is taken; the others are listed as comments. Force another with `--asc-cg <path>` / `--dsc-cg <path>`.
* `swath = 0` means the sub-swath was not found in the .sml files: set 1, 2 or 3.
* A site with one geometry only gets one `[tracks.*]` section; the decomposition is then skipped.
* **Indirasagar** (large reservoir): consider `apply_water_mask = true` in `[hyp3]` (water masked before
  unwrapping) — decide before submitting, it applies to all pairs.
* **Cancano** (snow in winter): the same dates as SARscape are used; pairs across snow periods will be
  decorrelated, which the diagnostics will show.

## Step 4 — Check

```powershell
.\kgs.cmd cancano check
.\kgs.cmd indirasagar check
```

All packages, the CG reports and SARscape products must say `ok`, and `Earthdata token ok`.

## Step 5 — Dry run without credits (recommended, 15–40 min per site)

```powershell
.\kgs.cmd cancano selftest
```

Builds synthetic HyP3 interferograms from the SARscape histories (40 m, first 24 dates) and runs every
step below on them (diagnose, MintPy, tcoh-stats, masktest, sarscape-stats, points, report), in
`<site-root>\opensource_work\selftest`. If it finishes, everything works on this machine. The section
"SARscape products" of `<site-root>\opensource\selftest\report_<site>.md` is already the real result.

## Step 6 — Search the bursts

```powershell
.\kgs.cmd cancano hyp3-search
```

Must report all SARscape dates as complete (`64/64 dates complete` for Kali Gandaki). The number of bursts
per pair sets the cost (5x1 looks: 1 burst = 1 credit, 2 = 5, 3 = 10, 4 = 15 per pair).

## Step 7 — Cost, then submit

```powershell
.\kgs.cmd cancano hyp3-submit            # shows pairs, cost and credits left; submits nothing
.\kgs.cmd cancano hyp3-submit --yes      # submits; re-running never duplicates, failed jobs are resubmitted
```

HyP3 gives 8,000 free credits per month (Kali Gandaki used 2,375). `hyp3-submit` refuses if the cost
exceeds the credits left or `[hyp3] max_credits` (4,000). If both sites do not fit in one month, submit one
site now and the other next month, or reduce the network (`annual_pairs = false`) before submitting.
HyP3 jobs are publicly visible (ASF policy).

## Step 8 — Wait and download (within two weeks: HyP3 deletes products after ~14 days)

```powershell
.\kgs.cmd cancano hyp3-status
.\kgs.cmd cancano hyp3-download --wait
```

Only the window is kept (`<site-root>\opensource_work\<track>\hyp3`).

## Step 9 — Coherence diagnostics and the common reference pixel

```powershell
.\kgs.cmd cancano hyp3-diagnose
```

Writes, in `<site-root>\opensource\diagnostics`: `interferograms_<track>.csv` (per pair: baseline,
% of window in connected components, median coherence), `mean_corr_<track>.tif`,
`conncomp_fraction_<track>.tif`, `corr_ge04_fraction_<track>.tif` (open them in QGIS), `diagnose_<track>.json`,
and `reference_suggestion.json`: one pixel for both tracks with the highest mean coherence within 3 km of
the structure / SARscape references (`--radius-km 5` to search wider). MintPy uses it
(`reference_lalo = "auto"`); `reference_mask = "no"` avoids the Kali Gandaki failure ("reference point is in
masked OUT area"). Pairs without a perpendicular baseline are listed and excluded automatically.

## Step 10 — MintPy

```powershell
.\kgs.cmd cancano hyp3-mintpy
```

Logs: `<site-root>\opensource_work\<track>\logs\mintpy_hyp3_no.log`. `minNumPixel = 1` lets MintPy finish
even if almost no pixel passes temporal coherence 0.7 (as at Kali Gandaki); the statistics are the result.

## Step 11 — Results (the Kali Gandaki analyses)

```powershell
.\kgs.cmd cancano tcoh-stats                                  # temporal coherence vs noise null of the same network
.\kgs.cmd cancano masktest --threshold 0.55 --min-redundancy 1  # SARscape-like masking, MintPy default redundancy
.\kgs.cmd cancano masktest --threshold 0.4  --min-redundancy 0  # gaps bridged by minimum norm
.\kgs.cmd cancano sarscape-stats                              # PS/DS, coherence, network size, inversion cc
.\kgs.cmd cancano points --threshold 0.7                      # open-source points (GeoPackage)
.\kgs.cmd cancano points --threshold 0.55
.\kgs.cmd cancano report                                      # <site-root>\opensource\report_cancano.md
```

Each mask test copies `ifgramStack.h5` into its own folder (a few GB per track; check free space with
`check`). How to read the report:

* **Temporal coherence vs noise null**: if the observed median / 90th / 99th percentiles match the null,
  the time series is indistinguishable from noise in that network (Kali Gandaki: 0.05 / 0.10 / 0.14 vs
  null 0.054 / 0.098 / 0.138).
* **Mask tests**: when pixels use fewer interferograms than unknown dates, the null approaches 1, so a
  high temporal coherence after masking is not evidence of signal (Kali Gandaki: 0.90–0.93 with 27–29 pairs).
* **Distance to the reference**: "good" pixels clustered within ~1 km of the reference pixel are a
  referencing artefact.
* **SARscape**: PS/DS counts, coherence by type, points above 0.4 / 0.55 / 0.75, inferred DS network size,
  independent PS targets (5 m), inversion cc statistics.

## Step 12 (two geometries) — point-by-point comparison with SARscape

```powershell
.\kgs.cmd cancano products
.\kgs.cmd cancano compare
```

As for Kali Gandaki: open-source values at every SARscape point, decomposition, offset scan, and
`<site-root>\opensource\comparison\hyp3_no\comparison_report.md`. Meaningful only where the open-source run
has coherent pixels.

## What to send back for the manuscripts

`report_<site>.md`, the `diagnostics\*.json` and `diagnostics\interferograms_*.csv` files of each site
(small text files). Never send the Earthdata token.

## Troubleshooting

| Message | Fix |
|---|---|
| `Environment not found` | `$env:KGENV = "<path to envs\kali-hyp3>"` or `.\setup_windows.cmd <folder>` |
| `No CG_report.txt under ...` | wrong `--sarscape-root`; search again (step 3) |
| `ASF returned no bursts` | window or track wrong in the config; internet/proxy |
| `Bursts are not contiguous` | window spans a gap; narrow `window_snwe` of that track |
| `Estimated cost ... exceeds` | wait for next month, `annual_pairs = false`, or larger looks |
| `SVD did not converge` | a pair without baseline slipped through: add it to `[mintpy.extra] excludeDate12` |
| `reference point is in masked OUT area` | keep `reference_mask = "no"`; or set `reference_lalo = [lat, lon]` |
| products expired | `hyp3-submit --yes` resubmits them (credits again) |
