# Open-source InSAR (ASF HyP3 + MintPy) for Cancano and Indirasagar

The same chain and analyses that were run for Kali Gandaki, for the two other case sites. Everything is written
inside `G:\InSAR\MultisiteAgenticAI\work\<site>\hyp3`; the SARscape folders are only read.

**Kali Gandaki is not repeated here.** Its open-source run is finished and stays in
`G:\InSAR\Kaligandaki\Langgraph` (`opensource_work`, `opensource`). Its configuration is kept for reference in
`reference\` only; `kgs kaligandaki ...` refuses to run. To show its open-source points on the multisite page,
uncomment `[products.os_ascending]` in `sites\kaligandaki\settings.toml` (read in place, nothing copied).

```
SARscape folders of the site ──► kgs new-site ──► opensource\sites\<site>\config_hyp3.toml
   (CG_report.txt, mean_geo,        (tracks, dates, sub-swath, window, SARscape reference, products)
    point shapefiles, Ref_GCP)
ASF HyP3 (burst interferograms, 5x1 looks ~20 m) ──► download + clip ──► hyp3-diagnose ──► MintPy
──► tcoh-stats (noise null) ──► masktest ──► sarscape-stats ──► points / products ──► report_<site>.md
```

All commands are typed in **PowerShell** in the repository folder (`G:\InSAR\MultisiteAgenticAI\repo`),
after `setup_server.cmd` (main README, step 3).

## 1. Earthdata token (shared by both sites)

Create a token at <https://urs.earthdata.nasa.gov> (Generate Token, valid 60 days), copy it, then:

```powershell
.\opensource\kgs.cmd cancano set-earthdata-token      # after step 2; paste at the hidden prompt
```

It is stored DPAPI-encrypted in `G:\InSAR\MultisiteAgenticAI\work\env` and used by both sites. If pasting into
the hidden prompt does not work in the remote session, keep it in the clipboard and use it for the current
PowerShell window only: `$env:EARTHDATA_TOKEN = (Get-Clipboard).Trim()`. Never paste the token into a chat,
an e-mail or a file in the repository.

## 2. Site configurations (only the folders you named)

```powershell
.\opensource\kgs.cmd new-site --name cancano `
    --sarscape-root "F:\InSAR_122\Cancano diga, Adda River" `
    --search "Ascending\Preferences_PS_processing" --search "Descending\Preference_PS_processing" `
    --search "Combined Shape" `
    --site-root G:\InSAR\MultisiteAgenticAI\work\cancano\hyp3 `
    --env-dir G:\InSAR\MultisiteAgenticAI\work\env `
    --site-lonlat 10.3192 46.5163

.\opensource\kgs.cmd new-site --name indirasagar `
    --sarscape-root G:\InSAR\IndiraSagar `
    --site-root G:\InSAR\MultisiteAgenticAI\work\indirasagar\hyp3 `
    --env-dir G:\InSAR\MultisiteAgenticAI\work\env `
    --site-lonlat 76.4715 22.2844
```

`--search` limits the search to the given sub-folders (other processings in the Cancano folder are ignored).
`--site-lonlat` is the structure of interest (here the Cancano II dam and the Indira Sagar dam wall); it sets
the local statistics and the area where the MintPy reference pixel is chosen. Each command prints the tracks,
sub-swath, dates, reference date, analysis window, SARscape product and reference point, and writes
`opensource\sites\<site>\config_hyp3.toml`. **Check it** (`notepad opensource\sites\cancano\config_hyp3.toml`):

* `sarscape_product` must be the product you analysed: for Cancano the `*_PS_55_0.shp` files (new-site takes
  the product with most points, which may be the 50% one); for Indirasagar choose the PS
  (`preference_PS_65_0.shp`) or the E-SBAS (`2_PS_DS_65_0.shp`) product to compare with.
* If a pass has several SARscape processings (PS and SBAS/E-SBAS for Indirasagar), the one with a point product
  and most dates is taken; the others are listed as comments. Force one with `--asc-cg <path>` / `--dsc-cg <path>`
  (the `connection_graph\CG_report.txt` of that processing).
* `swath = 0` means the sub-swath was not found in the .sml files: set 1, 2 or 3.
* Indirasagar has one geometry (descending): one `[tracks.descending]` section, no decomposition; use the
  `points` step, not `products`.
* Indirasagar (large reservoir): consider `apply_water_mask = true` in `[hyp3]` before submitting.
* Cancano (snow in winter): pairs across snow periods decorrelate; the diagnostics will show it.

Commit the two configuration files to GitHub (they contain no secret) so they are versioned.

## 3. Check and dry run (no credits)

```powershell
.\opensource\kgs.cmd cancano check
.\opensource\kgs.cmd cancano selftest          # synthetic interferograms, 15-40 min; runs every step
```

## 4. Search, cost, submit, download

```powershell
.\opensource\kgs.cmd cancano hyp3-search       # all SARscape dates must be complete
.\opensource\kgs.cmd cancano hyp3-submit       # shows pairs, cost and credits left; submits nothing
.\opensource\kgs.cmd cancano hyp3-submit --yes # submits (max_credits guard; re-running never duplicates)
.\opensource\kgs.cmd cancano hyp3-status
.\opensource\kgs.cmd cancano hyp3-download --wait
```

Cost with 5x1 looks: 1 burst = 1 credit, 2 bursts = 5, 3 = 10, 4 = 15 per pair; 8,000 free credits per month.
Submit one site per month if both together exceed the monthly credits.

## 5. Time series and results

```powershell
.\opensource\kgs.cmd cancano hyp3-diagnose
.\opensource\kgs.cmd cancano hyp3-mintpy
.\opensource\kgs.cmd cancano tcoh-stats
.\opensource\kgs.cmd cancano masktest
.\opensource\kgs.cmd cancano sarscape-stats
.\opensource\kgs.cmd cancano products          # two geometries: LOS + vertical/east in the agent's format
.\opensource\kgs.cmd indirasagar points        # one geometry: points with temporal coherence >= 0.7
.\opensource\kgs.cmd cancano report            # work\cancano\hyp3\opensource\report_cancano.md
```

The points then appear automatically on the multisite page as the optional datasets `os_ascending`,
`os_descending` (Cancano) and `os_descending` (Indirasagar) of `sites\<site>\settings.toml`; the connector notices
the new files within `data_check_minutes` and uploads them.

Background documents of the Kali Gandaki route: `docs\README_HYP3_WINDOWS.md`, `docs\README_kaligandaki_route.md`.
