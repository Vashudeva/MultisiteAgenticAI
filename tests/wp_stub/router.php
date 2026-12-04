<?php
/* php -S 127.0.0.1:8099 tests/wp_stub/router.php  - serves the msai REST API and a test page without WordPress.
 * Leaflet and Geoman are served from MSAI_STUB_NODE (npm install leaflet@1.9.4 @geoman-io/leaflet-geoman-free@2.20.2). */
require __DIR__ . '/stub.php';
$plugin = dirname(__DIR__, 2) . '/web/mu-plugins';
require $plugin . '/msai-map.php';
do_action('init');
do_action('rest_api_init');
$path = parse_url($_SERVER['REQUEST_URI'], PHP_URL_PATH);
$node = getenv('MSAI_STUB_NODE') ?: '/tmp/wpstub/node_modules';

if (strpos($path, '/plugin/') === 0 || strpos($path, '/lib/') === 0) {
    $file = strpos($path, '/plugin/') === 0 ? $plugin . '/' . substr($path, 8) : $node . '/' . substr($path, 5);
    if (!is_file($file)) { http_response_code(404); exit; }
    $types = array('js' => 'application/javascript', 'css' => 'text/css', 'png' => 'image/png');
    header('Content-Type: ' . ($types[pathinfo($file, PATHINFO_EXTENSION)] ?? 'application/octet-stream'));
    readfile($file); exit;
}
if (strpos($path, '/wp-json/') === 0) {
    $rel = substr($path, strlen('/wp-json/'));
    header('Content-Type: application/json');
    foreach ($GLOBALS['stub_routes'] as list($ns, $route, $args)) {
        if (strpos($rel, $ns) !== 0) { continue; }
        $tail = substr($rel, strlen($ns));
        if (!preg_match('#^' . $route . '$#', $tail, $m)) { continue; }
        if (strtoupper($_SERVER['REQUEST_METHOD']) !== $args['methods']) { continue; }
        $req = new WP_REST_Request();
        foreach ($m as $k => $v) { if (!is_int($k)) { $req[$k] = $v; } }
        foreach ($_SERVER as $k => $v) { if (strpos($k, 'HTTP_') === 0) { $req->headers[strtolower(str_replace('_', '-', substr($k, 5)))] = $v; } }
        $req->query = $_GET; $req->body = file_get_contents('php://input');
        $perm = $args['permission_callback'];
        if ($perm !== '__return_true' && !$perm($req)) { http_response_code(401); echo json_encode(array('message' => 'unauthorised')); exit; }
        $out = $args['callback']($req);
        if ($out instanceof WP_Error) { http_response_code($out->data['status'] ?? 400); echo json_encode(array('code' => $out->code, 'message' => $out->message)); exit; }
        echo json_encode($out); exit;
    }
    http_response_code(404); echo json_encode(array('message' => 'no route')); exit;
}
// test page: the plugin markup with local copies of Leaflet and Geoman
$rest = rest_url(MSAI_NS . '/');
?><!DOCTYPE html><html><head><meta charset="utf-8"><title>msai test page</title>
<link rel="stylesheet" href="/lib/leaflet/dist/leaflet.css"><link rel="stylesheet" href="/lib/@geoman-io/leaflet-geoman-free/dist/leaflet-geoman.css">
<link rel="stylesheet" href="/plugin/msai-assets/app.css"></head><body style="margin:0;padding:10px;overflow-x:hidden">
<?php echo msai_markup(); ?>
<script src="/lib/leaflet/dist/leaflet.js"></script><script src="/lib/@geoman-io/leaflet-geoman-free/dist/leaflet-geoman.min.js"></script>
<script>window.MsaiConfig = {rest: <?php echo json_encode($rest); ?>};</script><script src="/plugin/msai-assets/app.js"></script>
</body></html>
