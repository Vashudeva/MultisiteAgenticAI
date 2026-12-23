<?php
/**
 * Plugin Name: Multisite InSAR AI Map
 * Description: One public map for several InSAR case sites (Kali Gandaki, Cancano, Indirasagar, ...). WordPress only
 *              queues questions; one connector per site on the research computer answers them (REST namespace msai/v1).
 *              Independent of the Kaligandaki AI plugin (kali/v1, kali/v2): no shared options, routes or files.
 * Version: 1.1.7
 */
if (!defined('ABSPATH')) { exit; }

const MSAI_NS = 'msai/v1';
const MSAI_VERSION = '1.1.7';
const MSAI_OFFLINE_AFTER = 90;      // seconds without contact before a site is shown as offline

function msai_page_slug() { return apply_filters('msai_page_slug', 'multisiteai'); }
function msai_fail($message, $code = 400) { return new WP_Error('msai', $message, array('status' => $code)); }
function msai_is_key($s) { return is_string($s) && preg_match('/^[a-z][a-z0-9_]{1,29}$/D', $s); }

function msai_auth($request) {
    $expected = get_option('msai_bridge_token');
    $provided = $request->get_header('X-MSAI-Bridge-Key');
    return is_string($expected) && is_string($provided) && strlen($provided) > 20 && hash_equals($expected, $provided);
}

function msai_dir($site = null) {
    $uploads = wp_upload_dir();
    $dir = trailingslashit($uploads['basedir']) . 'msai-data' . ($site ? '/' . $site : '');
    if (!is_dir($dir)) {
        wp_mkdir_p($dir);
        @file_put_contents(trailingslashit($uploads['basedir']) . 'msai-data/index.html', '');
    }
    return $dir;
}

/* ---------------------------------------------------------------- per-site state (one option per site, no races) */
function msai_site_keys() { return array_values(array_filter((array) get_option('msai_site_keys', array()), 'msai_is_key')); }
function msai_meta($site) { $m = get_option('msai_meta_' . $site); return is_array($m) ? $m : null; }
function msai_online($site) {
    $last = (int) get_option('msai_hb_' . $site, 0);
    return $last > 0 && (time() - $last) < MSAI_OFFLINE_AFTER;
}
function msai_touch($site) { update_option('msai_hb_' . $site, time(), false); }
function msai_dataset_keys($site) {
    $m = msai_meta($site);
    $keys = array();
    if ($m && isset($m['datasets'])) { foreach ($m['datasets'] as $d) { $keys[] = $d['key']; } }
    return $keys;
}
function msai_structure_names($site) {
    $m = msai_meta($site);
    $names = array();
    if ($m && isset($m['structures']['features'])) {
        foreach ($m['structures']['features'] as $f) { $names[] = $f['properties']['name']; }
    }
    return $names;
}

/* ---------------------------------------------------------------- validation */
function msai_num($v) { return is_numeric($v) && is_finite((float) $v); }

function msai_bbox_of($site) {
    $m = msai_meta($site);
    if ($m && isset($m['bbox']) && is_array($m['bbox']) && count($m['bbox']) === 4) { return $m['bbox']; }
    return null;
}

/** Point, LineString or Polygon (one ring, <= 240 vertices), at most 0.45 deg across, near the site. */
function msai_valid_geometry($geometry, $site) {
    if (!is_array($geometry)) { return false; }
    $type = isset($geometry['type']) ? $geometry['type'] : '';
    if (!in_array($type, array('Point', 'LineString', 'Polygon'), true)) { return false; }
    $coords = isset($geometry['coordinates']) ? $geometry['coordinates'] : null;
    if (!is_array($coords)) { return false; }
    if ($type === 'Point') { $points = array($coords); }
    elseif ($type === 'LineString') { $points = $coords; }
    else {
        if (count($coords) !== 1 || !is_array($coords[0])) { return false; }
        $points = $coords[0];
    }
    $n = count($points);
    if ($n === 0 || $n > 240 || ($type === 'LineString' && $n < 2) || ($type === 'Polygon' && $n < 4)) { return false; }
    $box = msai_bbox_of($site);
    $xmin = 999; $xmax = -999; $ymin = 999; $ymax = -999;
    foreach ($points as $p) {
        if (!is_array($p) || count($p) < 2 || !msai_num($p[0]) || !msai_num($p[1])) { return false; }
        $x = (float) $p[0]; $y = (float) $p[1];
        if ($x < -180 || $x > 180 || $y < -90 || $y > 90) { return false; }
        if ($box && ($x < $box[0] - 0.3 || $x > $box[2] + 0.3 || $y < $box[1] - 0.3 || $y > $box[3] + 0.3)) { return false; }
        $xmin = min($xmin, $x); $xmax = max($xmax, $x); $ymin = min($ymin, $y); $ymax = max($ymax, $y);
    }
    if (($xmax - $xmin) > 0.45 || ($ymax - $ymin) > 0.45) { return false; }
    if ($type === 'Polygon' && $points[0] !== $points[$n - 1]) { return false; }
    return true;
}

/** Polygon / MultiPolygon of a named structure (from the connector), checked and rounded. */
function msai_clean_area($g) {
    if (!is_array($g) || !in_array($g['type'] ?? '', array('Polygon', 'MultiPolygon'), true) || !is_array($g['coordinates'] ?? null)) { return null; }
    $polys = $g['type'] === 'Polygon' ? array($g['coordinates']) : $g['coordinates'];
    $count = 0; $out = array();
    foreach ($polys as $poly) {
        if (!is_array($poly)) { return null; }
        $rings = array();
        foreach ($poly as $ring) {
            if (!is_array($ring) || count($ring) < 4) { return null; }
            $r = array();
            foreach ($ring as $p) {
                if (!is_array($p) || count($p) < 2 || !msai_num($p[0]) || !msai_num($p[1])) { return null; }
                $x = round((float) $p[0], 7); $y = round((float) $p[1], 7);
                if ($x < -180 || $x > 180 || $y < -90 || $y > 90) { return null; }
                $r[] = array($x, $y);
                if (++$count > 3000) { return null; }
            }
            $rings[] = $r;
        }
        $out[] = $rings;
    }
    return $g['type'] === 'Polygon' ? array('type' => 'Polygon', 'coordinates' => $out[0])
                                    : array('type' => 'MultiPolygon', 'coordinates' => $out);
}

function msai_text($v, $max = 200) { return substr(sanitize_text_field((string) $v), 0, $max); }

/** Site description sent by a connector: only known fields, bounded sizes. */
function msai_clean_meta($m) {
    if (!is_array($m)) { return null; }
    $out = array(
        'label' => msai_text($m['label'] ?? '', 120),
        'description' => msai_text($m['description'] ?? '', 400),
        'reference_name' => msai_text($m['reference_name'] ?? '', 80),
        'note' => msai_text($m['note'] ?? '', 400),
        'reference' => null, 'bbox' => null, 'zoom' => null, 'datasets' => array(),
        'structures' => array('type' => 'FeatureCollection', 'features' => array()),
        'updated' => time());
    $ref = $m['reference'] ?? null;
    if (is_array($ref) && count($ref) === 2 && msai_num($ref[0]) && msai_num($ref[1])) {
        $out['reference'] = array((float) $ref[0], (float) $ref[1]);
    }
    $b = $m['bbox'] ?? null;
    if (is_array($b) && count($b) === 4 && count(array_filter($b, 'msai_num')) === 4 &&
        $b[0] < $b[2] && $b[1] < $b[3] && $b[0] >= -180 && $b[2] <= 180 && $b[1] >= -90 && $b[3] <= 90) {
        $out['bbox'] = array_map('floatval', $b);
    }
    if (msai_num($m['zoom'] ?? null)) { $out['zoom'] = max(3, min(18, (int) $m['zoom'])); }
    foreach (array_slice((array) ($m['datasets'] ?? array()), 0, 12) as $d) {
        if (!is_array($d) || !msai_is_key($d['key'] ?? null)) { continue; }
        $out['datasets'][] = array('key' => $d['key'], 'label' => msai_text($d['label'] ?? $d['key'], 120),
            'kind' => msai_text($d['kind'] ?? '', 20), 'method' => msai_text($d['method'] ?? '', 80),
            'geometry' => msai_text($d['geometry'] ?? '', 20), 'points' => max(0, (int) ($d['points'] ?? 0)),
            'first' => msai_text($d['first'] ?? '', 10), 'last' => msai_text($d['last'] ?? '', 10),
            'observations' => max(0, (int) ($d['observations'] ?? 0)), 'unit' => 'mm/yr');
    }
    $features = $m['structures']['features'] ?? array();
    foreach (array_slice(is_array($features) ? $features : array(), 0, 60) as $f) {
        if (!is_array($f)) { continue; }
        $g = msai_clean_area($f['geometry'] ?? null);
        $p = isset($f['properties']) && is_array($f['properties']) ? $f['properties'] : array();
        $name = msai_text($p['name'] ?? '', 60);
        if (!$g || $name === '') { continue; }
        $out['structures']['features'][] = array('type' => 'Feature', 'geometry' => $g, 'properties' => array(
            'name' => $name, 'label' => msai_text($p['label'] ?? $name, 160), 'kind' => msai_text($p['kind'] ?? '', 30),
            'group' => msai_text($p['group'] ?? '', 30)));
    }
    return $out;
}

/** Candidate outlines returned with an answer (screening hulls). */
function msai_clean_annotations($items, $site) {
    if (!is_array($items)) { return array(); }
    $out = array();
    foreach (array_slice($items, 0, 24) as $f) {
        if (!is_array($f) || ($f['type'] ?? null) !== 'Feature') { continue; }
        $g = $f['geometry'] ?? null;
        if (!is_array($g) || ($g['type'] ?? null) !== 'Polygon' || !msai_valid_geometry($g, $site)) { continue; }
        $p = isset($f['properties']) && is_array($f['properties']) ? $f['properties'] : array();
        $out[] = array('type' => 'Feature', 'geometry' => $g, 'properties' => array(
            'dataset' => msai_text($p['dataset'] ?? '', 30),
            'rank' => max(1, min(3, (int) ($p['rank'] ?? 1))),
            'count' => max(0, (int) ($p['count'] ?? 0)),
            'value' => msai_num($p['value'] ?? null) ? (float) $p['value'] : null,
            'title' => msai_text($p['title'] ?? 'Candidate area', 120),
            'caution' => 'Screening-only buffered convex hull; NOT a validated deformation or hazard perimeter.'));
    }
    return $out;
}

/* ---------------------------------------------------------------- setup, admin page */
add_action('init', function () {
    if (!get_option('msai_bridge_token')) {
        add_option('msai_bridge_token', wp_generate_password(64, false, false), '', false);
    }
    add_shortcode('msai_map', 'msai_markup');
});

add_action('admin_menu', function () {
    add_management_page('Multisite InSAR AI Bridge', 'Multisite InSAR AI Bridge', 'manage_options', 'msai-bridge', function () {
        if (!current_user_can('manage_options')) { return; }
        $token = get_option('msai_bridge_token', '');
        $page = home_url('/' . msai_page_slug() . '/');
        echo '<div class="wrap"><h1>Multisite InSAR AI &mdash; Research computer bridge</h1>';
        echo '<p>Map page: <a href="' . esc_url($page) . '">' . esc_html($page) . '</a> (or any page with the shortcode <code>[msai_map]</code>).</p>';
        echo '<p><strong>Private bridge key.</strong> Paste it only into <code>msai web-key</code> on the research computer. Never put it in a page, an e-mail or a file under version control.</p>';
        echo '<p><code style="display:block;max-width:900px;word-break:break-all;padding:12px">' . esc_html($token) . '</code></p>';
        echo '<h2>Sites</h2><table class="widefat striped" style="max-width:900px"><thead><tr><th>Site</th><th>Connector</th><th>Last contact</th><th>Map layers (points shown / points in product)</th></tr></thead><tbody>';
        $keys = msai_site_keys();
        if (!$keys) { echo '<tr><td colspan="4">No site has connected yet. Start <code>msai web</code> on the research computer.</td></tr>'; }
        foreach ($keys as $site) {
            $m = msai_meta($site); $last = (int) get_option('msai_hb_' . $site, 0);
            $layers = (array) get_option('msai_layers_' . $site, array());
            $txt = array();
            foreach ($layers as $k => $c) { $txt[] = esc_html($k) . ': ' . (int) ($c['count'] ?? 0) . ' / ' . (int) ($c['total'] ?? 0); }
            echo '<tr><td><strong>' . esc_html($site) . '</strong><br>' . esc_html($m['label'] ?? '') . '</td><td>' .
                 (msai_online($site) ? 'online' : 'offline') . '</td><td>' . ($last ? esc_html(human_time_diff($last) . ' ago') : '&ndash;') .
                 '</td><td>' . implode('<br>', $txt) . '</td></tr>';
        }
        echo '</tbody></table></div>';
    });
});

/* ---------------------------------------------------------------- page */
function msai_on_map_page() {
    if (is_admin() || !is_singular()) { return false; }
    $post = get_post();
    return is_page(msai_page_slug()) || ($post && has_shortcode((string) $post->post_content, 'msai_map'));
}

add_action('wp_enqueue_scripts', function () {
    if (!msai_on_map_page()) { return; }
    wp_enqueue_style('msai-leaflet', 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.css', array(), '1.9.4');
    wp_enqueue_style('msai-geoman', 'https://unpkg.com/@geoman-io/leaflet-geoman-free@2.20.2/dist/leaflet-geoman.css', array('msai-leaflet'), '2.20.2');
    wp_enqueue_style('msai-map-style', plugins_url('msai-assets/app.css', __FILE__), array('msai-geoman'), MSAI_VERSION);
    wp_enqueue_script('msai-leaflet', 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.js', array(), '1.9.4', true);
    wp_enqueue_script('msai-geoman', 'https://unpkg.com/@geoman-io/leaflet-geoman-free@2.20.2/dist/leaflet-geoman.min.js', array('msai-leaflet'), '2.20.2', true);
    wp_enqueue_script('msai-map-ui', plugins_url('msai-assets/app.js', __FILE__), array('msai-geoman'), MSAI_VERSION, true);
    wp_localize_script('msai-map-ui', 'MsaiConfig', array('rest' => esc_url_raw(rest_url(MSAI_NS . '/'))));
}, 15);

function msai_markup() {
    static $done = false;
    if ($done) { return ''; }
    $done = true;
    return '<section id="msai-app" class="msai-app" aria-label="Multisite InSAR map">'
      . '<header class="msai-head"><div><span class="msai-eyebrow">E2E FUTURE / EARTH OBSERVATION</span>'
      . '<h2>InSAR monitoring of dams, bridges and hydropower</h2>'
      . '<p>Sentinel-1 InSAR results for several case sites. Choose a site, look at the measurement points, and ask the local AI on the research computer.</p></div>'
      . '<span id="msai-status" class="msai-status">Checking connection…</span></header>'
      . '<nav id="msai-sites" class="msai-sites" aria-label="Case sites"></nav>'
      . '<p id="msai-site-text" class="msai-site-text"></p>'
      . '<div class="msai-layout"><div class="msai-map-pane"><div id="msai-map" aria-label="Map with InSAR measurement points"></div>'
      . '<div class="msai-map-foot"><span id="msai-count">Loading map…</span><span id="msai-period"></span></div>'
      . '<div class="msai-mapdata"><div class="msai-mapdata-row">'
      . '<label for="msai-layer">Points shown on the map</label><select id="msai-layer"></select>'
      . '<div class="msai-legend" aria-hidden="true"><span>−<span id="msai-clip-lo">10</span></span><i id="msai-ramp"></i><span>+<span id="msai-clip-hi">10</span> mm/yr</span></div>'
      . '<span class="msai-clipbox"><label for="msai-clip">Colour scale limit (mm/yr)</label><select id="msai-clip"><option>2</option><option>5</option><option selected>10</option><option>20</option><option>40</option></select></span>'
      . '</div><p class="msai-muted" id="msai-legend-note">Velocity along the product\'s direction (line of sight, vertical or east-west). Red: away from the satellite / down / west.</p></div></div>'
      . '<aside class="msai-side">'
      . '<h3 class="msai-first">Ask the local AI</h3>'
      . '<label for="msai-scope" hidden>What to analyse</label><select id="msai-scope" hidden>'
      . '<option value="global">The whole analysis window</option><option value="structure">A named structure</option><option value="selection">The shape I draw on the map</option></select>'
      . '<div id="msai-structure-box"><label for="msai-structure">Structure</label><select id="msai-structure"></select></div>'
      . '<div id="msai-draw-box"><p class="msai-muted">Use the map toolbar: marker, line, rectangle or polygon. Only the last shape is analysed.</p>'
      . '<label for="msai-buffer">Marker radius / line buffer (m)</label><input id="msai-buffer" type="number" value="200" min="30" max="1000" step="10" />'
      . '<div id="msai-selection" class="msai-selection">No area drawn</div></div>'
      . '<label for="msai-dataset" hidden>Product</label><select id="msai-dataset" hidden></select>'
      . '<div id="msai-chat" class="msai-chat" aria-live="polite"></div>'
      . '<label for="msai-question">Question</label><textarea id="msai-question" rows="4" maxlength="500"></textarea>'
      . '<button id="msai-ask" type="button">Ask</button>'
      . '<p id="msai-ask-status" class="msai-muted" role="status" aria-live="polite">The AI runs on the research computer, not on this website.</p>'
      . '</aside></div>'
      . '<div class="msai-results"><h3>Detailed explanation</h3><pre id="msai-answer">Ask a question on the right. The short answer appears there; the full explanation appears here. Answers come from the measured values; the text is written by a local language model.</pre>'
      . '<div id="msai-areas"></div><div id="msai-charts"></div></div>'
      . '<p class="msai-disclaimer">Research prototype · Screening results from Sentinel-1 InSAR, not a safety assessment or warning system. Basemaps © OpenStreetMap contributors; imagery © Esri and its data providers.</p>'
      . '</section>';
}

add_filter('the_content', function ($content) {
    if (!is_admin() && is_main_query() && in_the_loop() && is_page(msai_page_slug()) && !has_shortcode($content, 'msai_map')) {
        return $content . msai_markup();
    }
    return $content;
}, 20);

/* ---------------------------------------------------------------- REST API */
add_action('rest_api_init', function () {

    register_rest_route(MSAI_NS, '/status', array('methods' => 'GET', 'permission_callback' => '__return_true',
        'callback' => function () {
            $sites = array();
            foreach (msai_site_keys() as $site) {
                $m = msai_meta($site);
                if (!$m) { continue; }
                $layers = (array) get_option('msai_layers_' . $site, array());
                $sites[$site] = array_merge($m, array('online' => msai_online($site), 'layers' => $layers));
            }
            return array('sites' => (object) $sites, 'order' => array_keys($sites), 'version' => MSAI_VERSION);
        }));

    register_rest_route(MSAI_NS, '/points/(?P<site>[a-z][a-z0-9_]{1,29})/(?P<dataset>[a-z][a-z0-9_]{1,29})', array(
        'methods' => 'GET', 'permission_callback' => '__return_true',
        'callback' => function ($request) {
            $site = $request['site']; $dataset = $request['dataset'];
            if (!in_array($dataset, msai_dataset_keys($site), true)) { return msai_fail('Unknown site or product.', 404); }
            $bbox = array_map('trim', explode(',', (string) $request->get_param('bbox')));
            if (count($bbox) !== 4 || count(array_filter($bbox, 'msai_num')) !== 4) { return msai_fail('Four numeric bbox values required.'); }
            $bbox = array_map('floatval', $bbox);
            if ($bbox[0] > $bbox[2] || $bbox[1] > $bbox[3]) { return msai_fail('Invalid bounding box.'); }
            $limit = min(6000, max(100, (int) ($request->get_param('limit') ?: 4000)));
            $path = msai_dir($site) . '/' . $dataset . '.ndjson';
            $features = array(); $matched = 0;
            if (is_file($path)) {
                $handle = fopen($path, 'rb');
                if (!$handle) { return msai_fail('Layer could not be read.', 500); }
                while (($line = fgets($handle)) !== false) {
                    $p = json_decode($line, true);
                    if (!is_array($p) || count($p) < 6) { continue; }
                    $x = (float) $p[0]; $y = (float) $p[1];
                    if ($x < $bbox[0] || $x > $bbox[2] || $y < $bbox[1] || $y > $bbox[3]) { continue; }
                    $matched++;
                    if (count($features) < $limit) {
                        $features[] = array($x, $y, $p[2], $p[3], $p[4], $p[5]);
                    }
                }
                fclose($handle);
            }
            return array('site' => $site, 'dataset' => $dataset, 'fields' => array('lon', 'lat', 'v', 'coherence', 'scatterer', 'id'),
                         'points' => $features, 'matched' => $matched, 'truncated' => $matched > $limit);
        }));

    register_rest_route(MSAI_NS, '/ask', array('methods' => 'POST', 'permission_callback' => '__return_true',
        'callback' => function ($request) {
            $d = $request->get_json_params();
            if (!is_array($d)) { return msai_fail('Expected JSON.'); }
            $site = (string) ($d['site'] ?? '');
            if (!msai_is_key($site) || !msai_meta($site)) { return msai_fail('Unknown site.'); }
            if (!msai_online($site)) { return msai_fail('The AI for this site is offline. The map stays available.', 503); }
            $scope = (string) ($d['scope'] ?? 'global');
            $dataset = (string) ($d['dataset'] ?? 'all');
            $question = trim(wp_strip_all_tags((string) ($d['question'] ?? '')));
            $radius = (float) ($d['radius_m'] ?? 200);
            $geometry = $d['geometry'] ?? null;
            $structure = msai_text($d['structure'] ?? '', 60);
            if (!in_array($scope, array('global', 'selection', 'structure'), true) ||
                !($dataset === 'all' || in_array($dataset, msai_dataset_keys($site), true)) ||
                strlen($question) < 8 || strlen($question) > 600 || !is_finite($radius) || $radius < 30 || $radius > 1000) {
                return msai_fail('Invalid scope, product, question or radius.');
            }
            if ($scope === 'selection' && !msai_valid_geometry($geometry, $site)) {
                return msai_fail('Draw a marker, line, rectangle or polygon near the site first.');
            }
            if ($scope === 'structure' && !in_array($structure, msai_structure_names($site), true)) {
                return msai_fail('Choose one of the named structures of this site.');
            }
            if ($scope !== 'selection') { $geometry = null; }
            if ($scope !== 'structure') { $structure = ''; }
            $ip = (string) ($_SERVER['REMOTE_ADDR'] ?? 'unknown');
            $rate_key = 'msai_rate_' . md5($ip);
            $used = (int) get_transient($rate_key);
            if ($used >= 6 && !current_user_can('manage_options')) { return msai_fail('Hourly question limit reached. Please try later.', 429); }
            $queue = array_values(array_filter((array) get_option('msai_pending_' . $site, array()), function ($id) {
                return get_transient('msai_job_' . $id) !== false;
            }));
            if (count($queue) >= 15) { return msai_fail('The AI queue of this site is full. Try again later.', 503); }
            $id = bin2hex(random_bytes(16));
            $job = array('status' => 'pending', 'created' => time(), 'site' => $site,
                'input' => array('site' => $site, 'scope' => $scope, 'dataset' => $dataset, 'question' => $question,
                                 'geometry' => $geometry, 'radius_m' => $radius, 'structure' => $structure),
                'answer' => '', 'statistics' => array(), 'annotations' => array());
            set_transient('msai_job_' . $id, $job, HOUR_IN_SECONDS);
            $queue[] = $id;
            update_option('msai_pending_' . $site, $queue, false);
            set_transient($rate_key, $used + 1, HOUR_IN_SECONDS);
            return array('job_id' => $id, 'status' => 'pending', 'position' => count($queue));
        }));

    register_rest_route(MSAI_NS, '/job/(?P<id>[a-f0-9]{32})', array('methods' => 'GET', 'permission_callback' => '__return_true',
        'callback' => function ($request) {
            $job = get_transient('msai_job_' . $request['id']);
            if (!is_array($job)) { return msai_fail('Job expired or not found.', 404); }
            return array('status' => $job['status'], 'site' => $job['site'], 'answer' => $job['answer'],
                         'statistics' => $job['statistics'], 'annotations' => $job['annotations']);
        }));

    /* ---------- connector routes (bridge key) */
    $site_of = function ($request) {
        $d = $request->get_json_params();
        $site = is_array($d) ? (string) ($d['site'] ?? '') : '';
        return msai_is_key($site) ? $site : null;
    };

    register_rest_route(MSAI_NS, '/worker/ping', array('methods' => 'POST', 'permission_callback' => 'msai_auth',
        'callback' => function ($request) use ($site_of) {
            $site = $site_of($request);
            if (!$site) { return msai_fail('Site key missing.'); }
            msai_touch($site);
            return array('status' => 'online', 'site' => $site, 'registered' => (bool) msai_meta($site));
        }));

    register_rest_route(MSAI_NS, '/worker/register', array('methods' => 'POST', 'permission_callback' => 'msai_auth',
        'callback' => function ($request) use ($site_of) {
            $site = $site_of($request);
            $d = $request->get_json_params();
            $meta = msai_clean_meta($d['meta'] ?? null);
            if (!$site || !$meta || !$meta['datasets']) { return msai_fail('Invalid site description.'); }
            update_option('msai_meta_' . $site, $meta, false);
            $keys = msai_site_keys();
            if (!in_array($site, $keys, true)) { $keys[] = $site; update_option('msai_site_keys', $keys, false); }
            // forget layers of products that are no longer offered
            $layers = (array) get_option('msai_layers_' . $site, array());
            $valid = msai_dataset_keys($site);
            foreach (array_keys($layers) as $k) {
                if (!in_array($k, $valid, true)) { unset($layers[$k]); @unlink(msai_dir($site) . '/' . $k . '.ndjson'); }
            }
            update_option('msai_layers_' . $site, $layers, false);
            msai_touch($site);
            return array('status' => 'registered', 'site' => $site, 'datasets' => count($meta['datasets']),
                         'structures' => count($meta['structures']['features']));
        }));

    register_rest_route(MSAI_NS, '/worker/next', array('methods' => 'POST', 'permission_callback' => 'msai_auth',
        'callback' => function ($request) use ($site_of) {
            $site = $site_of($request);
            if (!$site) { return msai_fail('Site key missing.'); }
            msai_touch($site);
            $queue = (array) get_option('msai_pending_' . $site, array());
            while ($queue) {
                $id = array_shift($queue);
                $job = get_transient('msai_job_' . $id);
                if (is_array($job) && $job['status'] === 'pending' && $job['site'] === $site) {
                    $job['status'] = 'processing';
                    set_transient('msai_job_' . $id, $job, HOUR_IN_SECONDS);
                    update_option('msai_pending_' . $site, array_values($queue), false);
                    return array('job_id' => $id, 'input' => $job['input']);
                }
            }
            update_option('msai_pending_' . $site, array(), false);
            return array('job_id' => null);
        }));

    register_rest_route(MSAI_NS, '/worker/result', array('methods' => 'POST', 'permission_callback' => 'msai_auth',
        'callback' => function ($request) use ($site_of) {
            $site = $site_of($request);
            $d = $request->get_json_params();
            if (!$site || !preg_match('/^[a-f0-9]{32}$/D', (string) ($d['job_id'] ?? ''))) { return msai_fail('Invalid job identifier.'); }
            $id = (string) $d['job_id'];
            $job = get_transient('msai_job_' . $id);
            if (!is_array($job) || $job['status'] !== 'processing' || $job['site'] !== $site) { return msai_fail('Job is no longer processing.', 409); }
            $answer = is_string($d['answer'] ?? null) ? $d['answer'] : '';
            $job['answer'] = substr(wp_strip_all_tags($answer), 0, 28000);
            $job['status'] = !empty($d['error']) ? 'error' : 'done';
            $job['statistics'] = is_array($d['statistics'] ?? null) ? array_slice($d['statistics'], 0, 24) : array();
            $job['annotations'] = msai_clean_annotations($d['annotations'] ?? array(), $site);
            set_transient('msai_job_' . $id, $job, HOUR_IN_SECONDS);
            msai_touch($site);
            return array('status' => 'saved', 'results' => count($job['statistics']), 'map_annotations' => count($job['annotations']));
        }));

    register_rest_route(MSAI_NS, '/worker/ingest', array('methods' => 'POST', 'permission_callback' => 'msai_auth',
        'callback' => function ($request) use ($site_of) {
            $site = $site_of($request);
            $d = $request->get_json_params();
            $name = (string) ($d['dataset'] ?? '');
            if (!$site || !in_array($name, msai_dataset_keys($site), true)) { return msai_fail('Unknown site or product (register the site first).'); }
            $items = $d['rows'] ?? null;
            if (!is_array($items) || count($items) > 500) { return msai_fail('Up to 500 records per chunk.'); }
            $box = msai_bbox_of($site);
            $rows = array();
            foreach ($items as $r) {
                if (!is_array($r) || count($r) !== 6 || !msai_num($r[0]) || !msai_num($r[1])) { return msai_fail('Invalid point record.'); }
                $x = (float) $r[0]; $y = (float) $r[1];
                if ($x < -180 || $x > 180 || $y < -90 || $y > 90) { return msai_fail('Invalid point coordinates.'); }
                if ($box && ($x < $box[0] - 1 || $x > $box[2] + 1 || $y < $box[1] - 1 || $y > $box[3] + 1)) { continue; }
                $rows[] = wp_json_encode(array(round($x, 7), round($y, 7),
                    msai_num($r[2]) ? round((float) $r[2], 3) : null, msai_num($r[3]) ? round((float) $r[3], 3) : null,
                    substr(sanitize_text_field((string) $r[4]), 0, 20), (int) $r[5])) . "\n";
            }
            $reset = !empty($d['reset']);
            $file = msai_dir($site) . '/' . $name . '.ndjson';
            $written = file_put_contents($file, implode('', $rows), $reset ? LOCK_EX : (FILE_APPEND | LOCK_EX));
            if ($written === false) { return msai_fail('Failed writing the layer.', 500); }
            $layers = (array) get_option('msai_layers_' . $site, array());
            $count = ($reset ? 0 : (int) ($layers[$name]['count'] ?? 0)) + count($rows);
            $layers[$name] = array('count' => $count, 'total' => max(0, (int) ($d['total'] ?? $count)), 'updated' => time());
            update_option('msai_layers_' . $site, $layers, false);
            msai_touch($site);
            return array('status' => 'ok', 'site' => $site, 'dataset' => $name, 'uploaded_count' => $count);
        }));
});
