<?php
// Switches web services on and makes sure the token the backend is configured with
// (MOODLE_TOKEN) exists for a dedicated non-admin service account on the restricted
// "LMS Bridge service". Run on every container start, after the plugin was installed
// or upgraded: a no-op on a site that is already set up, and what makes a brand new
// Moodle usable without anybody clicking through the admin pages.
//
// The token comes from the environment instead of being generated here, so the value the
// backend already has stays valid across a rebuilt Moodle. It is never printed.
define('CLI_SCRIPT', true);
require('/var/www/html/config.php');

\core\session\manager::set_user(get_admin());

// 1. Web services and the REST protocol.
set_config('enablewebservices', 1);
$protocols = array_values(array_filter(explode(',', (string) get_config('core', 'webserviceprotocols'))));
if (!in_array('rest', $protocols, true)) {
    $protocols[] = 'rest';
    set_config('webserviceprotocols', implode(',', $protocols));
    echo "REST protocol enabled\n";
}

// 2. The restricted service, its dedicated account and the token (local_lms_bridge owns and tests this).
$token = getenv('MOODLE_TOKEN');
$token = ($token === false || $token === '') ? null : $token;
try {
    $user = \local_lms_bridge\service_account::ensure($token);
} catch (\moodle_exception $e) {
    fwrite(STDERR, trim($e->getMessage() . ' ' . $e->debuginfo) . "\n");
    exit(1);
}
echo $token === null
    ? "MOODLE_TOKEN is not set: no web service token was created\n"
    : "web service token ready for '{$user->username}'\n";
