# Tests

None of the real InSAR products are needed; the tests build synthetic products with the folder layout and the
attribute names of each site's SARscape files (including the cases the code must handle: `Scatterer` vs
`scatterer`, `Z` / `h` / `DEM` elevation fields, an SBAS vector without lon/lat fields, without a velocity field
and without a .prj file, a product one folder deeper than `settings.toml` says, a 60% variant that must not be
taken, and a folder outside the named ones).

```bash
python tests/make_synthetic.py /tmp/msai_test --scale 0.2       # --scale 1 = real point counts (Cancano 183,104)
export MSAI_ROOT=/tmp/msai_test/root
for s in kaligandaki cancano indirasagar; do
  MSAI_SETTINGS=/tmp/msai_test/settings/$s/settings.toml python -m msai_agent selftest
done
python tests/run_e2e.py /tmp/msai_test                            # plugin + connectors + questions (needs php)
```

`wp_stub/` is a minimal stand-in for the WordPress functions used by `web/mu-plugins/msai-map.php`
(test use only; never install it on a website). `php -S 127.0.0.1:8099 tests/wp_stub/router.php` serves the
REST API and a test page with the plugin's markup.

Results of the last run (4 Dec 2026, synthetic data, scale 0.2): guard cases 23/23 (Kali Gandaki),
14/14 (Cancano), 14/14 (Indirasagar); smoke tests 44/44, 28/28, 39/39; end-to-end global / structure / drawn-area
questions passed. Kali Gandaki outputs are identical to those of the original `kali_agent` on the same input
(clusters, elevation check, area, zone and double-difference results). Cancano at full size (183,104 points,
66 dates): reading 6 s, screening 20–30 s per correction, 1.6 GB memory.
