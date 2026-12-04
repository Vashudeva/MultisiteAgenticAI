# HyP3 for all sites and the ENVI vs HyP3 comparison: every step, in order

Research question: does the agent give the same answers, and plan as reliably, when it works on ENVI (SARscape)
products as on open-source ASF HyP3 + MintPy products, at Kali Gandaki, Indira Sagar and Cancano?

| Site | ENVI (SARscape) datasets | HyP3 datasets | HyP3 status |
|---|---|---|---|
| Kali Gandaki | ascending, descending, vertical, east | os_ascending, os_descending, os_vertical, os_east | done (G:\InSAR\Kaligandaki\Langgraph), read in place |
| Indira Sagar | ps, esbas, sbas (descending only) | os_descending | to produce (Part C) |
| Cancano | ascending, descending, vertical, east | os_ascending, os_descending, os_vertical, os_east | to produce (Part D) |

Three levels of comparison, per site and then all sites together:

1. **Products**: point counts, density at the structure, share of ENVI points with a HyP3 pixel within 30 m,
   velocity r, bias (mostly the different reference point) and RMSE after removing the bias.
2. **Agent answers**: the same agent tools on both families: clusters, velocity-elevation gradient, kappa,
   reference-area anomaly, the rate of every registered structure (relative to the window median) and every
   zone double difference. Consistent = counts within 25 %, gradients/anomalies same sign, rates within
   their combined 95 % intervals.
3. **Planner**: the same held-out questions asked of the ENVI and the HyP3 dataset (`benchmark.json`, tasks
   with the same `pair`), scored per product family.

Every command below is typed in **PowerShell**. Server: everything stays in `G:\InSAR\MultisiteAgenticAI`;
Cancano SARscape data is only read from `F:\InSAR_122`; Kali Gandaki HyP3 points are only read from
`G:\InSAR\Kaligandaki\Langgraph`.

---

## Part A. Laptop: push this version to GitHub

```powershell
cd "D:\InSAR\Final PS Points\MultisiteAgenticAI"
powershell -ExecutionPolicy Bypass -File tools\push_to_github.ps1 -Message "HyP3 for all sites, ENVI vs HyP3 comparison"
```

(or Ctrl+Shift+B in VS Code). It must end with the push succeeding.

## Part B. Server: pull, test, and run Kali Gandaki at once

**B1. Pull**

```powershell
$env:GIT_CONFIG_GLOBAL="G:\InSAR\MultisiteAgenticAI\work\env\gitconfig"
cd G:\InSAR\MultisiteAgenticAI\repo
git pull
```

**B2. Kali Gandaki HyP3 files are where the settings expect them**

```powershell
Get-ChildItem G:\InSAR\Kaligandaki\Langgraph\opensource\points\hyp3_no\os_native_*.gpkg
```

Four files are expected: `os_native_ascending`, `_descending`, `_vertical`, `_east`. If they have other names
or lie in another folder, tell Claude; the `[products.os_*]` blocks in `sites\kaligandaki\settings.toml` must be
corrected (missing files are skipped, never an error).

**B3. Check and self-test all three sites**

```powershell
.\msai kaligandaki check
.\msai kaligandaki selftest
.\msai indirasagar selftest
.\msai cancano selftest
```

`check` must list `os_ascending ... os_east` with their point counts. Each selftest must end with all guard and
smoke tests passed. Kali Gandaki must still reproduce the manuscript numbers: **if any differs, stop and report it.**

**B4. Kali Gandaki comparison (works now)**

```powershell
.\msai kaligandaki compare
```

Result: `G:\InSAR\MultisiteAgenticAI\work\kaligandaki\outputs\compare_envi_hyp3\report_kaligandaki.md`
(plus `agreement.csv`, `answers.csv`). First run: several minutes (it builds the screening tables of the HyP3 datasets).

## Part C. Server: HyP3 for Indira Sagar

**C1. NASA Earthdata token (once, for both sites).** In a browser: https://urs.earthdata.nasa.gov, sign in
(free account), "Generate Token", copy it. Never paste it in a chat, an e-mail or a repository file.

**C2. Site configuration**

```powershell
.\opensource\kgs.cmd new-site --name indirasagar `
    --sarscape-root G:\InSAR\IndiraSagar `
    --site-root G:\InSAR\MultisiteAgenticAI\work\indirasagar\hyp3 `
    --env-dir G:\InSAR\MultisiteAgenticAI\work\env `
    --site-lonlat 76.4715 22.2844
notepad opensource\sites\indirasagar\config_hyp3.toml
```

In Notepad check, then save:
* `sarscape_product` = the ENVI product to compare with: PS `preference_PS_65_0.shp` (or E-SBAS `2_PS_DS_65_0.shp`).
* `swath` is 1, 2 or 3 (0 = not found: set it).
* In `[hyp3]`: `apply_water_mask = true` (large reservoir).

**C3. Token, check, free dry run (15-40 min)**

```powershell
.\opensource\kgs.cmd indirasagar set-earthdata-token
.\opensource\kgs.cmd indirasagar check
.\opensource\kgs.cmd indirasagar selftest
```

If pasting into the hidden prompt fails, copy the token and run `$env:EARTHDATA_TOKEN = (Get-Clipboard).Trim()`
in this window instead (valid for this window only).

**C4. Search, cost, submit**

```powershell
.\opensource\kgs.cmd indirasagar hyp3-search
.\opensource\kgs.cmd indirasagar hyp3-submit
```

`hyp3-submit` prints the pairs, the cost and your credits; it submits nothing. 8,000 free credits per month
(1 burst = 1 credit per pair, 2 = 5, 3 = 10, 4 = 15). If the cost fits:

```powershell
.\opensource\kgs.cmd indirasagar hyp3-submit --yes
```

HyP3 jobs are publicly visible on ASF, and finished products are deleted after about two weeks.

**C5. Wait and download** (ASF's queue: hours to a day or two; re-running is safe)

```powershell
.\opensource\kgs.cmd indirasagar hyp3-status
.\opensource\kgs.cmd indirasagar hyp3-download --wait
```

**C6. Time series and points**

```powershell
.\opensource\kgs.cmd indirasagar hyp3-diagnose
.\opensource\kgs.cmd indirasagar hyp3-mintpy
.\opensource\kgs.cmd indirasagar tcoh-stats
.\opensource\kgs.cmd indirasagar masktest
.\opensource\kgs.cmd indirasagar sarscape-stats
.\opensource\kgs.cmd indirasagar points
.\opensource\kgs.cmd indirasagar report
.\msai indirasagar check
.\msai indirasagar compare
```

`check` must now list `os_descending`. `compare` writes
`work\indirasagar\outputs\compare_envi_hyp3\report_indirasagar.md` (PS, E-SBAS and SBAS each against HyP3).

## Part D. Server: HyP3 for Cancano

Submit Cancano after Indira Sagar's `hyp3-submit --yes` only if the credits left cover its cost; otherwise next month.

```powershell
.\opensource\kgs.cmd new-site --name cancano `
    --sarscape-root "F:\InSAR_122\Cancano diga, Adda River" `
    --search "Ascending\Preferences_PS_processing" --search "Descending\Preference_PS_processing" `
    --search "Combined Shape" `
    --site-root G:\InSAR\MultisiteAgenticAI\work\cancano\hyp3 `
    --env-dir G:\InSAR\MultisiteAgenticAI\work\env `
    --site-lonlat 10.3192 46.5163
notepad opensource\sites\cancano\config_hyp3.toml
```

Check: `sarscape_product` = the `*_PS_55_0.shp` files (not the 50 % ones); `swath` not 0. Then:

```powershell
.\opensource\kgs.cmd cancano check
.\opensource\kgs.cmd cancano selftest
.\opensource\kgs.cmd cancano hyp3-search
.\opensource\kgs.cmd cancano hyp3-submit
.\opensource\kgs.cmd cancano hyp3-submit --yes
.\opensource\kgs.cmd cancano hyp3-status
.\opensource\kgs.cmd cancano hyp3-download --wait
.\opensource\kgs.cmd cancano hyp3-diagnose
.\opensource\kgs.cmd cancano hyp3-mintpy
.\opensource\kgs.cmd cancano tcoh-stats
.\opensource\kgs.cmd cancano masktest
.\opensource\kgs.cmd cancano sarscape-stats
.\opensource\kgs.cmd cancano products
.\opensource\kgs.cmd cancano report
.\msai cancano check
.\msai cancano compare
```

`products` writes `os_native_ascending/descending/vertical/east.gpkg`; `check` must list all four `os_*` datasets.
Expect winter (snow) decorrelation; `hyp3-diagnose` shows it.

## Part E. Server: planner benchmark and all-sites tables

The benchmark needs the local model. In a second PowerShell window start `.\msai web` (leave it running), then:

```powershell
cd G:\InSAR\MultisiteAgenticAI\repo
.\msai kaligandaki bench
.\msai indirasagar bench
.\msai cancano bench
.\msai compare-all
```

`bench` prints PASS/FAIL per question and totals per product family (`envi`, `hyp3`, `none` = refusals);
questions about HyP3 datasets not produced yet are skipped. `compare-all` writes
`G:\InSAR\MultisiteAgenticAI\work\comparison_all_sites\` (`comparison_all_sites.md`, `agreement_all_sites.csv`,
`answers_all_sites.csv`, `answers_consistency_by_level.csv`, `benchmark_all_sites.csv`): the tables for the manuscript.

## What changed in the repository for this

* `sites\kaligandaki\settings.toml`: the four Kali Gandaki HyP3 products (read in place); ENVI products'
  words no longer match "open-source ascending" etc.
* `sites\cancano\settings.toml`: HyP3 vertical and east added (written by `products`).
* `msai_agent\compare.py`, `msai <site> compare`, `msai compare-all`: levels 1 and 2.
* `msai_agent\bench.py`: score per product family; skips questions on datasets not produced yet.
* `msai_agent\guard.py`: "all datasets" / "both geometries" mean the SARscape products unless the question names
  open-source/HyP3 (so adding HyP3 products changes no existing answer).
* `sites\indirasagar\benchmark.json`, `sites\cancano\benchmark.json` (new), `sites\kaligandaki\benchmark.json`
  (HyP3 twins H* added; earlier tasks unchanged).
* `tests\synthetic_os.py`: synthetic HyP3 products for testing without data. Tested 4 Dec 2026 on synthetic data:
  all selftests pass with and without HyP3 products (Kali Gandaki 23/23 guard, 88/88 smoke; Cancano 14/14, 56/56;
  Indira Sagar 14/14, 52/52); every expected benchmark plan is accepted by the guard; `compare` and
  `compare-all` run for all three sites.

The files written by `new-site` (`opensource\sites\<site>\config_hyp3.toml`) stay on the server; `git pull`
does not touch them. Copy them to the laptop if you want them versioned.
