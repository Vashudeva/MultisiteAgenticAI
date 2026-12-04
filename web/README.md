# Multisite InSAR map (WordPress must-use plugin `msai-map`)

One public page for all case sites. WordPress stores the map layers and queues visitors' questions; the
answers are computed on the research computer (GEOK_Lab1) by one connector per site, which polls the website
over HTTPS (`msai web`). Shapefiles, the model and the bridge key never leave that computer.

The plugin is independent of the Kali Gandaki AI plugin: own REST namespace (`msai/v1`), own options
(`msai_*`), own upload folder (`wp-content/uploads/msai-data`), own page (`/multisiteai/`). The existing
`/kaligandakiai/` page and its connector keep working unchanged.

## Install (once)

1. In WordPress: **Pages → Add New**, title e.g. *InSAR case sites*, slug `multisiteai`, publish (set it to
   *Private* if it should stay private for now). Any other page works too if it contains the shortcode `[msai_map]`.
2. Copy the plugin files into `wp-content/mu-plugins/` on the web host:
   * with SSH: `WP_ROOT=/home/ACCOUNT/public_html sh web/install.sh`
   * or with cPanel → File Manager: upload `mu-plugins/msai-map.php` into `public_html/wp-content/mu-plugins/`
     and the folder `mu-plugins/msai-assets/` (both files) next to it.
3. Open `https://e2e-future.org/wp-json/msai/v1/status` → `{"sites":{},"order":[],...}` means the plugin runs.
4. **Tools → Multisite InSAR AI Bridge** shows the private bridge key and, later, the state of every site.

## REST API (msai/v1)

| route | who | purpose |
|---|---|---|
| `GET status` | public | sites, their datasets, named structures, connector online/offline, layer counts |
| `GET points/<site>/<dataset>?bbox=W,S,E,N&limit=4000` | public | map points in view |
| `POST ask` | public, 6 per hour per IP | queue a question (`site`, `scope` = global / structure / selection, `dataset`, `question`, `structure` or `geometry`) |
| `GET job/<id>` | public | answer, statistics (time series) and candidate outlines |
| `POST worker/ping, register, next, result, ingest` | bridge key (`X-MSAI-Bridge-Key`) | used by the connectors only |

## Test without WordPress

`tests/wp_stub/` contains a minimal stand-in for the WordPress functions the plugin uses, so the plugin, the
connectors and the page can be tested together on any computer with PHP (see `tests/README.md`).
