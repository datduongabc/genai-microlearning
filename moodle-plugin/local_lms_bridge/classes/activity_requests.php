<?php
namespace local_lms_bridge;

defined('MOODLE_INTERNAL') || die();

/** Keep the course module ID even if the web service response never reaches the app. */
final class activity_requests {
    public static function create(string $kind, array $params, \Closure $create): int {
        global $DB;

        $requestid = $params['requestid'];
        $courseid = $params['courseid'];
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
            $sectionid = $params['sectionid'] ?? -1;
            $bookrequestid = $params['bookrequestid'] ?? '';
            if ($bookrequestid !== '') {
                $book = $DB->get_record('local_lms_bridge_exports', [
                    'requestid' => $bookrequestid, 'courseid' => $courseid, 'kind' => 'book',
                ]);
                if (!$book) {
                    throw new \invalid_parameter_exception('Unknown Book request for this course');
                }
                self::require_live_activities($book);
                $sectionid = (int) $book->sectionid;
            }
            $saved = null;
            if ($requestid !== '') {
                $acknowledged = $params['acknowledgedcmids'] ?? [];
                $saved = $DB->get_record('local_lms_bridge_exports', ['requestid' => $requestid]);
                if ($saved) {
                    if ((int) $saved->courseid !== $courseid || $saved->kind !== $kind) {
                        throw new \invalid_parameter_exception('requestid is already used for another activity');
                    }
                    if ($kind === 'lti') {
                        // The activity belongs to the item and course even after the teacher moves it.
                        if ($DB->record_exists('course_modules', [
                            'id' => $saved->cmid, 'course' => $courseid, 'deletioninprogress' => 0,
                        ])) {
                            return (int) $saved->cmid;
                        }
                    } else {
                        self::require_live_activities($saved, $acknowledged);
                        if ($sectionid !== 0 && (int) $saved->sectionid !== $sectionid) {
                            throw new \invalid_parameter_exception('requestid is already used for another section');
                        }
                        return (int) $saved->cmid;
                    }
                }
                if ($acknowledged) {
                    throw new \moodle_exception('publishactivitymissing', 'local_lms_bridge');
                }
            }

            // The receipt must commit with the activity so a retry can distinguish a rollback from a lost response.
            $transaction = $DB->start_delegated_transaction();
            try {
                $sectionnum = $params['sectionnum'];
                if ($sectionid === 0) {
                    $section = \core_courseformat\formatactions::section($courseid)->create();
                    $sectionid = (int) $section->id;
                    $sectionnum = (int) $section->section;
                } else if ($sectionid > 0) {
                    $sectionnum = $DB->get_field('course_sections', 'section', ['id' => $sectionid, 'course' => $courseid]);
                    if ($sectionnum === false) {
                        throw new \moodle_exception('publishactivitymissing', 'local_lms_bridge');
                    }
                    $sectionnum = (int) $sectionnum;
                }
                $cmid = $create($sectionnum);
                if ($requestid !== '') {
                    $actualsection = (int) $DB->get_field('course_modules', 'section', ['id' => $cmid], MUST_EXIST);
                    if ($sectionid > 0 && $actualsection !== $sectionid) {
                        throw new \invalid_parameter_exception('Moodle section changed during activity creation');
                    }
                    $receipt = (object) [
                        'requestid' => $requestid,
                        'courseid' => $courseid,
                        'sectionid' => $actualsection,
                        'kind' => $kind,
                        'cmid' => $cmid,
                    ];
                    if ($saved) {
                        $receipt->id = $saved->id;
                        $DB->update_record('local_lms_bridge_exports', $receipt);
                    } else {
                        $DB->insert_record('local_lms_bridge_exports', $receipt);
                    }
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

    private static function require_live_activities(\stdClass $receipt, array $acknowledged = []): void {
        global $DB;
        $cmids = array_unique([...$acknowledged, (int) $receipt->cmid]);
        [$insql, $params] = $DB->get_in_or_equal($cmids, SQL_PARAMS_NAMED);
        $params += ['course' => $receipt->courseid, 'section' => $receipt->sectionid];
        if (!$receipt->sectionid || $DB->count_records_select(
            'course_modules',
            "id $insql AND course = :course AND section = :section AND deletioninprogress = 0",
            $params
        ) !== count($cmids)) {
            throw new \moodle_exception('publishactivitymissing', 'local_lms_bridge');
        }
    }
}
