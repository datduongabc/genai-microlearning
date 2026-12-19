<?php
namespace local_lms_bridge;

defined('MOODLE_INTERNAL') || die();

/**
 * Provisions the only account allowed to call the restricted lms_bridge service: a non-admin user
 * with a minimal system role, the sole authorised user of the service, and (optionally) the token
 * the backend is configured with. Idempotent, so it can run on every container start.
 */
final class service_account {
    public const USERNAME = 'lms_bridge_service';
    public const ROLE = 'lms_bridge_service';
    public const CAPABILITIES = [
        'webservice/rest:use',
        'local/lms_bridge:use',
        'moodle/course:view',
        'moodle/course:viewhiddencourses',
        'moodle/course:manageactivities',
        'mod/book:addinstance',
        'mod/lti:addinstance',
        'mod/quiz:addinstance',
        'mod/qbank:addinstance',
        'moodle/question:add',
        'moodle/question:managecategory',
        'mod/quiz:manage',
        'mod/quiz:viewreports',
    ];

    /** Returns the service user. A null token leaves existing tokens untouched. */
    public static function ensure(?string $token): \stdClass {
        global $CFG, $DB;
        require_once($CFG->dirroot . '/user/lib.php');
        require_once($CFG->dirroot . '/webservice/lib.php');

        if ($token !== null && !preg_match('/^[A-Za-z0-9]{32}$/', $token)) {
            throw new \invalid_parameter_exception("The token must be 32 letters or digits, as Moodle's own tokens are");
        }
        $service = $DB->get_record('external_services', ['shortname' => 'lms_bridge']);
        if (!$service) {
            throw new \coding_exception("The 'lms_bridge' web service does not exist: local_lms_bridge is not installed");
        }
        if (!$service->enabled || !$service->restrictedusers || $service->requiredcapability !== 'local/lms_bridge:use') {
            $service->enabled = 1;
            $service->restrictedusers = 1;
            $service->requiredcapability = 'local/lms_bridge:use';
            $DB->update_record('external_services', $service);
        }

        // auth='webservice' blocks interactive login while allowing token-based REST calls.
        $user = $DB->get_record('user', ['username' => self::USERNAME, 'mnethostid' => $CFG->mnet_localhost_id, 'deleted' => 0]);
        if (!$user) {
            $userid = user_create_user((object) [
                'username' => self::USERNAME,
                'auth' => 'webservice',
                'confirmed' => 1,
                'mnethostid' => $CFG->mnet_localhost_id,
                'firstname' => 'LMS Bridge',
                'lastname' => 'Service',
                'email' => 'lms-bridge-service@example.invalid',
            ], false, false);
            $user = $DB->get_record('user', ['id' => $userid], '*', MUST_EXIST);
        } else if ($user->auth !== 'webservice' || !$user->confirmed || $user->suspended) {
            $user->auth = 'webservice';
            $user->confirmed = 1;
            $user->suspended = 0;
            $DB->update_record('user', $user);
        }

        $sysctx = \context_system::instance();
        $roleid = $DB->get_field('role', 'id', ['shortname' => self::ROLE])
            ?: create_role('LMS Bridge Service', self::ROLE, 'Dedicated non-admin role for local_lms_bridge web service calls');
        set_role_contextlevels($roleid, [CONTEXT_SYSTEM]);
        foreach (self::CAPABILITIES as $capability) {
            assign_capability($capability, CAP_ALLOW, $roleid, $sysctx->id, true);
        }
        role_assign($roleid, $user->id, $sysctx->id);

        $DB->delete_records_select('external_services_users', 'externalserviceid = ? AND userid <> ?', [$service->id, $user->id]);
        if (!$DB->record_exists('external_services_users', ['externalserviceid' => $service->id, 'userid' => $user->id])) {
            (new \webservice())->add_ws_authorised_user((object) ['externalserviceid' => $service->id, 'userid' => $user->id]);
        }

        if ($token === null) {
            return $user;
        }
        // The configured token is the only credential the backend uses on this service, so any other token on it
        // (or a legacy token owned by admin) is revoked: rotating it must not leave a leaked token working.
        $DB->delete_records_select('external_tokens', 'externalserviceid = ? AND (token <> ? OR userid <> ?)',
            [$service->id, $token, $user->id]);
        if (!$DB->record_exists('external_tokens', ['externalserviceid' => $service->id, 'userid' => $user->id, 'token' => $token])) {
            $generated = \core_external\util::generate_token(EXTERNAL_TOKEN_PERMANENT, $service, $user->id, $sysctx);
            $DB->set_field('external_tokens', 'token', $token, ['token' => $generated]);
        }
        return $user;
    }
}
