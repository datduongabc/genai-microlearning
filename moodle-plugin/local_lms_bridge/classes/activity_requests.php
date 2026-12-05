<?php
namespace local_lms_bridge;

defined('MOODLE_INTERNAL') || die();

/** Keep the course module ID even if the web service response never reaches the app. */
final class activity_requests {
    public static function create(string $kind, array $params, \Closure $create): int {
        global $DB;

        $requestid = $params['requestid'];
        $lock = null;
        if ($requestid !== '') {
            if (strlen($requestid) > 64) {
                throw new \invalid_parameter_exception('requestid must be at most 64 characters');
            }
            $factory = \core\lock\lock_config::get_lock_factory('local_lms_bridge_activity');
            $lock = $factory->get_lock($requestid, 10);
            if (!$lock) {
                throw new \moodle_exception('locktimeout');
            }
        }

        try {
            if ($requestid !== '') {
                $saved = $DB->get_record('local_lms_bridge_exports', ['requestid' => $requestid]);
                if ($saved) {
                    if ((int) $saved->courseid !== $params['courseid'] || (int) $saved->sectionnum !== $params['sectionnum']
                            || $saved->kind !== $kind) {
                        throw new \invalid_parameter_exception('requestid is already used for another activity');
                    }
                    return (int) $saved->cmid;
                }
            }

            // The receipt must commit with the activity so a retry can distinguish a rollback from a lost response.
            $transaction = $DB->start_delegated_transaction();
            try {
                $cmid = $create();
                if ($requestid !== '') {
                    $DB->insert_record('local_lms_bridge_exports', (object) [
                        'requestid' => $requestid,
                        'courseid' => $params['courseid'],
                        'sectionnum' => $params['sectionnum'],
                        'kind' => $kind,
                        'cmid' => $cmid,
                    ]);
                }
                $transaction->allow_commit();
            } catch (\Throwable $e) {
                try {
                    $transaction->rollback($e);
                } finally {
                    // Some internal Moodle writes open a transaction and throw without closing it.
                    if ($DB->is_transaction_started()) {
                        $DB->force_transaction_rollback();
                    }
                }
            }
            return $cmid;
        } finally {
            if ($lock) {
                $lock->release();
            }
        }
    }
}
