<?php
/* Minimal stand-in for the WordPress functions msai-map.php uses, to test the plugin without WordPress.
 * State (options, transients) is kept in $MSAI_STUB_DIR/options.json; uploads in $MSAI_STUB_DIR/uploads.
 * Test use only - never install this on a website. */
define('ABSPATH', __DIR__ . '/');
define('HOUR_IN_SECONDS', 3600);
$GLOBALS['stub_dir'] = getenv('MSAI_STUB_DIR') ?: sys_get_temp_dir() . '/msai_stub';
@mkdir($GLOBALS['stub_dir'] . '/uploads', 0777, true);
$GLOBALS['stub_actions'] = array(); $GLOBALS['stub_routes'] = array(); $GLOBALS['stub_shortcodes'] = array();
$GLOBALS['stub_admin'] = getenv('MSAI_STUB_ADMIN') === '1';

function stub_db() { $f = $GLOBALS['stub_dir'] . '/options.json'; return is_file($f) ? json_decode(file_get_contents($f), true) : array(); }
function stub_save($db) { file_put_contents($GLOBALS['stub_dir'] . '/options.json', json_encode($db), LOCK_EX); }
function get_option($k, $d = false) { $db = stub_db(); return array_key_exists($k, $db) ? $db[$k] : $d; }
function update_option($k, $v, $a = null) { $db = stub_db(); $db[$k] = $v; stub_save($db); return true; }
function add_option($k, $v, $x = '', $a = null) { if (get_option($k) === false) { update_option($k, $v); } return true; }
function set_transient($k, $v, $t) { update_option('_t_' . $k, array('v' => $v, 'e' => time() + $t)); return true; }
function get_transient($k) { $x = get_option('_t_' . $k); return (is_array($x) && $x['e'] > time()) ? $x['v'] : false; }
function wp_generate_password($n) { return substr(bin2hex(random_bytes($n)), 0, $n); }
function wp_upload_dir() { return array('basedir' => $GLOBALS['stub_dir'] . '/uploads'); }
function wp_mkdir_p($d) { return is_dir($d) || mkdir($d, 0777, true); }
function trailingslashit($s) { return rtrim($s, '/\\') . '/'; }
function wp_strip_all_tags($s) { return trim(strip_tags((string) $s)); }
function sanitize_text_field($s) { return trim(preg_replace('/\s+/', ' ', strip_tags((string) $s))); }
function wp_json_encode($v) { return json_encode($v); }
function current_user_can($c) { return $GLOBALS['stub_admin']; }
function esc_html($s) { return htmlspecialchars((string) $s, ENT_QUOTES); }
function esc_url($s) { return htmlspecialchars((string) $s, ENT_QUOTES); }
function esc_url_raw($s) { return (string) $s; }
function home_url($p = '') { return 'http://127.0.0.1:8099' . $p; }
function rest_url($p = '') { return 'http://127.0.0.1:8099/wp-json/' . $p; }
function plugins_url($p, $f) { return '/plugin/' . $p; }
function human_time_diff($t) { return (time() - $t) . ' s'; }
function add_action($h, $cb, $prio = 10, $n = 1) { $GLOBALS['stub_actions'][$h][] = $cb; }
function add_filter($h, $cb, $prio = 10, $n = 1) { $GLOBALS['stub_actions'][$h][] = $cb; }
function apply_filters($h, $v) { return $v; }
function do_action($h) { foreach ($GLOBALS['stub_actions'][$h] ?? array() as $cb) { $cb(); } }
function add_shortcode($tag, $cb) { $GLOBALS['stub_shortcodes'][$tag] = $cb; }
function has_shortcode($content, $tag) { return strpos((string) $content, '[' . $tag) !== false; }
function is_admin() { return false; }
function is_singular() { return true; }
function is_page($slug = '') { return true; }
function get_post() { return null; }
function is_main_query() { return true; }
function in_the_loop() { return true; }
function register_rest_route($ns, $route, $args) { $GLOBALS['stub_routes'][] = array($ns, $route, $args); }
function add_management_page() {}
class WP_Error { public $code; public $message; public $data;
    function __construct($c, $m, $d) { $this->code = $c; $this->message = $m; $this->data = $d; } }
class WP_REST_Request implements ArrayAccess {
    public $params = array(); public $headers = array(); public $query = array(); public $body = '';
    function get_header($n) { $k = strtolower(str_replace('_', '-', $n)); return $this->headers[$k] ?? null; }
    function get_json_params() { return json_decode($this->body, true); }
    function get_param($k) { return $this->query[$k] ?? null; }
    function offsetExists($o): bool { return isset($this->params[$o]); }
    function offsetGet($o): mixed { return $this->params[$o]; }
    function offsetSet($o, $v): void { $this->params[$o] = $v; }
    function offsetUnset($o): void { unset($this->params[$o]); }
}
