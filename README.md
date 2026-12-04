# MultisiteAgenticAI

Guarded agentic AI on Sentinel-1 InSAR results for three case sites of the PhD, with one public map page:

| site | key | InSAR products shown and analysed (SARscape) | named structures |
|---|---|---|---|
| Kali Gandaki A hydropower scheme, Nepal | `kaligandaki` | E-SBAS ascending (track 158), descending (track 92); vertical and east-west decomposition | headworks zones A–F, headworks, sectors (as in the Kali Gandaki agent) |
| Cancano II and San Giacomo dams, Italy | `cancano` | PS ascending, PS descending (55% threshold); vertical and east-west decomposition ("Combined Shape") | Cancano II dam, San Giacomo dam, study area |
| Indira Sagar dam and Jagmurti bridge, India | `indirasagar` | descending only (track 63): PS, E-SBAS, SBAS | dam wall, bridge, bridge zones Z1–Z5, powerhouse, power station area |

Open-source results (ASF HyP3 + MintPy) of Cancano and Indirasagar join the page automatically once produced
(`opensource\README.md`).

What it does, per site: reads the SARscape point products **read-only**, screens candidate clusters (raw and
elevation-adjusted), analyses named structures, drawn areas and single points, and answers questions through a
local language model (Ollama, `qwen2.5:7b`) whose plans pass a deterministic guard before any tool runs. The
website only queues questions; the answers are computed on the server.

## Everything on the server stays in `G:\InSAR\MultisiteAgenticAI`

```
G:\InSAR\MultisiteAgenticAI\
├─ repo\                     this repository (git clone)
├─ miniforge3\               conda, installed by setup_server.cmd
├─ envs\msai\                Python 3.11 environment (agent, website connector, MintPy, HyP3 SDK)
└─ work\
   ├─ kaligandaki\  cancano\  indirasagar\     cache, outputs, logs of each site
   ├─ cancano\hyp3\  indirasagar\hyp3\         open-source processing (opensource\README.md)
   ├─ env\                   bridge key and Earthdata token (encrypted for your Windows account), git config
   └─ tmp\  web\             temporary files, supervisor and Ollama logs
```

Read, never written, never copied:

| | folder |
|---|---|
| Kali Gandaki SARscape products | `G:\InSAR\Kaligandaki\Sarscape` (the existing agent, pages and open-source run in `G:\InSAR\Kaligandaki\Langgraph` are not touched) |
| Cancano SARscape products | `F:\InSAR_122\Cancano diga, Adda River\Ascending\Preferences_PS_processing`, `...\Descending\Preference_PS_processing`, `...\Combined Shape` |
| Indirasagar SARscape products | `G:\InSAR\IndiraSagar` |
| Ollama program and models | `G:\InSAR\Kaligandaki\Langgraph\ollama`, `...\ollama-models` (the same model serves both agents; not downloaded again) |

## Repository

```
msai.cmd               launcher:  msai <site> <command>   |   msai web
setup_server.cmd       one-time: Miniforge + environment inside G:\InSAR\MultisiteAgenticAI
environment.yml        the environment
msai.toml              settings shared by all sites (website, model, screening thresholds, enabled sites)
msai_agent\            the agent (generalised from the Kali Gandaki agent kali_agent; same tools and guard)
sites\<site>\          settings.toml (paths, products, reference point), sites.geojson (named structures),
                       selftest.json (guard cases); Kali Gandaki also masks.geojson, expected.json, benchmark.json
web\                   WordPress must-use plugin msai-map (page /multisiteai/, REST namespace msai/v1)
opensource\            HyP3 + MintPy chain (kgproc) for Cancano and Indirasagar
tests\                 synthetic products of all three sites, a WordPress stand-in, end-to-end test
tools\                 build_registers.py (how sites.geojson of Cancano and Indirasagar were made)
```

---

## Step by step (server GEOK_Lab1, PowerShell)

### 1. Put the code on GitHub (browser)

1. github.com → **New repository** → name `MultisiteAgenticAI`, **Private**, no README → Create.
2. On the empty repository page: **uploading an existing file** → drag in the **contents** of the unzipped folder
   `MultisiteAgenticAI` (all folders and files, including `.gitignore` and `.gitattributes`) → **Commit changes**.

### 2. Clone it on the server

```powershell
New-Item -ItemType Directory -Force G:\InSAR\MultisiteAgenticAI\work\env | Out-Null
$env:GIT_CONFIG_GLOBAL = "G:\InSAR\MultisiteAgenticAI\work\env\gitconfig"
cd G:\InSAR\MultisiteAgenticAI
git clone https://github.com/Vashudeva/MultisiteAgenticAI.git repo
cd repo
```

### 3. Python environment (once, 10–25 min)

```powershell
.\setup_server.cmd
```

Installs Miniforge in `G:\InSAR\MultisiteAgenticAI\miniforge3` and the environment in `...\envs\msai`; ends with
`Environment OK: MintPy 1.6.4`.

### 4. Find the products of each site

The settings were written from the laptop copies; folder or file names on the server may differ. For each site:

```powershell
.\msai sites
.\msai cancano discover        # every SARscape point product under the site folder; "->" marks the ones used
.\msai cancano check           # paths, products (points, dates), named structures, packages, Ollama
.\msai indirasagar discover
.\msai indirasagar check
.\msai kaligandaki check       # should list 20000 / 18649 / 5645 / 5686 points, all "ok"
```

`check` prints the file taken for every product. If one says **MISSING**, or the wrong variant was taken, put the
right path (relative to `data_root`, as `discover` lists it) under `file =` in `sites\<site>\settings.toml`.
Edit it on GitHub and `git pull` on the server, so the server has no local changes (the connector pulls updates
only when there are none).

### 5. Self-test and caches

```powershell
.\msai kaligandaki selftest    # guard cases + smoke tests + the manuscript numbers (must all pass)
.\msai cancano selftest        # guard cases + smoke tests
.\msai indirasagar selftest
.\msai cancano build           # screening caches (Cancano: some minutes); do it before the website asks
```

The Kali Gandaki numbers are recomputed from the same SARscape files with the same code as the existing agent;
if one differs, do not continue: the product files on the server differ from those of the manuscript.

### 6. Ask in the terminal (needs Ollama running)

```powershell
.\msai indirasagar ask "Analyse bridge zone Z3 in the PS and E-SBAS products"
.\msai cancano ask "Analyse the Cancano II dam in the vertical dataset after the elevation adjustment"
.\msai kaligandaki chat
```

If Ollama is not running (the Kali Gandaki connector normally keeps it running), `msai web` starts it.

### 7. Website (once)

Follow `web\README.md`: copy the plugin to `wp-content/mu-plugins/`, create the page with slug `multisiteai`
(private if you like), open **Tools → Multisite InSAR AI Bridge** and copy the bridge key, then on the server:

```powershell
.\msai web-key                 # paste the key at the hidden prompt; stored encrypted in work\env
.\msai cancano web-check
```

### 8. Run the website connectors

```powershell
.\msai web
```

Leave the window open (as for the Kali Gandaki connector). It starts one connector per site listed in
`msai.toml` `[sites] enabled`, uploads each site's description, named structures and map points (at most
60,000 points per layer for the map; the AI always uses every point), answers questions, restarts a connector
that stops, pulls new commits from GitHub every 5 minutes and restarts when code, settings or products change.
`Ctrl+C` stops everything. Logs: `work\web\supervisor.log`, `work\<site>\web\web.log`.

### 9. Open-source processing of Cancano and Indirasagar

`opensource\README.md` (new-site with only the named folders, Earthdata token, dry run, HyP3, MintPy, report).

**All steps in order, for all three sites, including the ENVI vs HyP3 comparison (`msai <site> compare`,
`msai compare-all`) and the planner benchmark per product family: [`HYP3_ALL_SITES_RUNBOOK.md`](HYP3_ALL_SITES_RUNBOOK.md).**

---

## Points to check before using the results

These were set from the laptop copies and the QGIS layers; they are not verified on the server data.

* **File names on the server** (step 4). For Cancano the 55% PS products and `combinedPS_decomposed_*.shp` are
  expected; for Indirasagar `preference_PS_65_0.shp`, `2_PS_DS_65_0.shp` and the SBAS vector
  `G_v8d0_h10d0_c0d6_0.shp`.
* **Named structures.** Cancano: dam outlines = convex hull of the PS points you clipped to each dam (QGIS clips
  ASC/DSC_PS55_*) and the crest line, buffered by 10 m. Indirasagar: your AOI outlines; bridge zones Z1–Z5 cut
  from the bridge outline halfway between the chainages of the points of `JagMurti_Bridge_PS_Structural_Zones`.
  Edit `sites\<site>\sites.geojson` in QGIS if you prefer other outlines or names.
* **Reference point** of each site (distances, "near the reference" counts, far-field sample of the elevation
  check): Cancano II dam crest centre (10.3192, 46.5163) and Indira Sagar dam wall centre (76.4715, 22.2844).
  These are not the SARscape reference points.
* **Screening thresholds** are those of the Kali Gandaki manuscript (`msai.toml [screening]`) for all sites. For
  the Cancano PS products (150,000–185,000 points) the neighbour statistics use the 64 nearest neighbours within
  100 m instead of every neighbour, to bound memory (tested: identical results when the limit is not reached).
* **22 m shift** of the Kali Gandaki vertical and east-west products: kept as in the manuscript (`shift_deg`);
  still an open decision.

## Tests without the server

```bash
python tests/make_synthetic.py /tmp/msai_test            # synthetic products with each site's folders and fields
MSAI_ROOT=/tmp/msai_test/root MSAI_SETTINGS=/tmp/msai_test/settings/cancano/settings.toml python -m msai_agent selftest
```

`tests\README.md` describes the end-to-end test with the WordPress stand-in and a browser.

## Working on the code from VS Code and pushing to GitHub

Open this folder in VS Code (File > Open Folder). One time only: create `.vscode\tasks.json` and paste in the content of
`tools\vscode_tasks.json`. After every change: **Ctrl+Shift+B**, type a short message, Enter. The task runs
`tools\push_to_github.ps1`, which commits all changes, brings in newer commits from GitHub and pushes. It refuses to
commit data files (`.shp .dbf .gpkg .h5` ...), files over 50 MB and anything that looks like a token or private key.
Terminal > Run Task > "Push to GitHub (dry run: report only)" shows what would happen without committing or pushing.
Needs Git for Windows and your name and GitHub e-mail set once (`git config --global user.name` / `user.email`).
On the server, `git pull` picks the changes up (the website connector does this itself every 5 minutes).

## Licence and citation

Code: MIT (`LICENSE`). Cite as in `CITATION.cff`. The InSAR products are not part of the repository.
