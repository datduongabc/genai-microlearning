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
require_once($CFG->libdir . '/adminlib.php');
require_once($CFG->dirroot . '/user/lib.php');
require_once($CFG->dirroot . '/webservice/lib.php');

\core\session\manager::set_user(get_admin());

// 1. Web services and the REST protocol.
set_config('enablewebservices', 1);
$protocols = array_values(array_filter(explode(',', (string) get_config('core', 'webserviceprotocols'))));
if (!in_array('rest', $protocols, true)) {
    $protocols[] = 'rest';
    set_config('webserviceprotocols', implode(',', $protocols));
    echo "REST protocol enabled\n";
}

// 2. The service that local_lms_bridge defines (db/services.php).
$service = $DB->get_record('external_services', ['shortname' => 'lms_bridge']);
if (!$service) {
    fwrite(STDERR, "The 'lms_bridge' web service does not exist: local_lms_bridge is not installed\n");
    exit(1);
}
$servicechanged = false;
if (!$service->enabled) {
    $service->enabled = 1;
    $servicechanged = true;
}
if (!$service->restrictedusers) {
    $service->restrictedusers = 1;
    $servicechanged = true;
}
if ($service->requiredcapability !== 'local/lms_bridge:use') {
    $service->requiredcapability = 'local/lms_bridge:use';
    $servicechanged = true;
}
if ($servicechanged) {
    $DB->update_record('external_services', $service);
}

// 3. Dedicated non-admin service account and minimal system role.
// auth='webservice' blocks interactive login while allowing token-based REST calls.
$serviceusername = 'lms_bridge_service';
$serviceuser = $DB->get_record('user', [
    'username' => $serviceusername,
    'mnethostid' => $CFG->mnet_localhost_id,
    'deleted' => 0,
]);
if (!$serviceuser) {
    $userid = user_create_user((object) [
        'username' => $serviceusername,
        'auth' => 'webservice',
        'confirmed' => 1,
        'mnethostid' => $CFG->mnet_localhost_id,
        'firstname' => 'LMS Bridge',
        'lastname' => 'Service',
        'email' => 'lms-bridge-service@example.invalid',
    ], false, false);
    $serviceuser = $DB->get_record('user', ['id' => $userid], '*', MUST_EXIST);
    echo "created service account '{$serviceuser->username}'\n";
} else {
    $userchanged = false;
    if ($serviceuser->auth !== 'webservice') {
        $serviceuser->auth = 'webservice';
        $userchanged = true;
    }
    if (!$serviceuser->confirmed) {
        $serviceuser->confirmed = 1;
        $userchanged = true;
    }
    if ($serviceuser->suspended) {
        $serviceuser->suspended = 0;
        $userchanged = true;
    }
    if ($userchanged) {
        $DB->update_record('user', $serviceuser);
    }
}

$sysctx = context_system::instance();
$role = $DB->get_record('role', ['shortname' => 'lms_bridge_service']);
if (!$role) {
    $roleid = create_role(
        'LMS Bridge Service',
        'lms_bridge_service',
        'Dedicated non-admin role for local_lms_bridge web service calls'
    );
} else {
    $roleid = (int) $role->id;
}
set_role_contextlevels($roleid, [CONTEXT_SYSTEM]);
$capabilities = [
    'webservice/rest:use',
    'local/lms_bridge:use',
    'moodle/course:view',
    'moodle/course:viewhiddencourses',
    'moodle/course:manageactivities',
    'mod/book:addinstance',
    'mod/quiz:addinstance',
    'mod/qbank:addinstance',
    'moodle/question:add',
    'moodle/question:managecategory',
    'mod/quiz:manage',
];
foreach ($capabilities as $capability) {
    assign_capability($capability, CAP_ALLOW, $roleid, $sysctx->id, true);
}
role_assign($roleid, $serviceuser->id, $sysctx->id);

// Only the dedicated service account may use the restricted lms_bridge service.
$removedusers = $DB->count_records_select(
    'external_services_users',
    'externalserviceid = ? AND userid <> ?',
    [$service->id, $serviceuser->id]
);
if ($removedusers > 0) {
    $DB->delete_records_select(
        'external_services_users',
        'externalserviceid = ? AND userid <> ?',
        [$service->id, $serviceuser->id]
    );
    echo "removed {$removedusers} unauthorized service user(s)\n";
}
if (!$DB->record_exists('external_services_users', ['externalserviceid' => $service->id, 'userid' => $serviceuser->id])) {
    (new webservice())->add_ws_authorised_user((object) [
        'externalserviceid' => $service->id,
        'userid' => $serviceuser->id,
    ]);
}

// 4. The token.
$wanted = getenv('MOODLE_TOKEN');
if ($wanted === false || $wanted === '') {
    echo "MOODLE_TOKEN is not set: no web service token was created\n";
    exit(0);
}
if (!preg_match('/^[A-Za-z0-9]{32}$/', $wanted)) {
    fwrite(STDERR, "MOODLE_TOKEN must be 32 letters or digits, as Moodle's own tokens are\n");
    exit(1);
}
// MOODLE_TOKEN in .env is the only credential the backend uses on this service, so any other
// token on it (or a legacy token owned by admin) is revoked. Rotating the token used to mean
// editing .env AND deleting the old token by hand in Moodle; forget the second step and a
// leaked token kept working.
$revoked = $DB->count_records_select(
    'external_tokens',
    'externalserviceid = ? AND (token <> ? OR userid <> ?)',
    [$service->id, $wanted, $serviceuser->id]
);
if ($revoked > 0) {
    $DB->delete_records_select(
        'external_tokens',
        'externalserviceid = ? AND (token <> ? OR userid <> ?)',
        [$service->id, $wanted, $serviceuser->id]
    );
    echo "revoked {$revoked} old web service token(s)\n";
}
if ($DB->record_exists('external_tokens', [
    'externalserviceid' => $service->id,
    'userid' => $serviceuser->id,
    'token' => $wanted,
])) {
    echo "web service token already present for '{$serviceuser->username}'\n";
    exit(0);
}
$generated = \core_external\util::generate_token(
    EXTERNAL_TOKEN_PERMANENT, $service, $serviceuser->id, $sysctx
);
$DB->set_field('external_tokens', 'token', $wanted, ['token' => $generated]);
echo "web service token created for '{$serviceuser->username}'\n";
