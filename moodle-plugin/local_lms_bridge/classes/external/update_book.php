<?php
namespace local_lms_bridge\external;

defined('MOODLE_INTERNAL') || die();

use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_multiple_structure;
use core_external\external_single_structure;
use core_external\external_value;
use local_lms_bridge\book_chapters;

/** Replace the chapters of a Book this plugin made, keeping the activity, its name and its place in the course. */
class update_book extends external_api {

    public static function execute_parameters(): external_function_parameters {
        return new external_function_parameters([
            'courseid' => new external_value(PARAM_INT, 'Moodle course ID'),
            'cmid' => new external_value(PARAM_INT, 'Course module ID of the Book'),
            'chapters' => new external_multiple_structure(
                new external_single_structure([
                    'title' => new external_value(PARAM_TEXT, 'Chapter title'),
                    'content' => new external_value(PARAM_RAW, 'Chapter HTML'),
                    'subchapter' => new external_value(PARAM_INT, '1 for a subchapter, else 0'),
                ])
            ),
            'actorid' => new external_value(PARAM_INT, 'Linked Moodle user whose capability authorizes this write'),
        ]);
    }

    public static function execute_returns(): external_value {
        return new external_value(PARAM_INT, 'Course module ID of the updated Book');
    }

    public static function execute(int $courseid, int $cmid, array $chapters, int $actorid): int {
        global $DB;
        $params = self::validate_parameters(self::execute_parameters(), [
            'courseid' => $courseid, 'cmid' => $cmid, 'chapters' => $chapters, 'actorid' => $actorid,
        ]);
        require_capability('local/lms_bridge:use', \context_system::instance());
        if (!$params['chapters']) {
            throw new \invalid_parameter_exception('chapters must not be empty');
        }
        foreach ($params['chapters'] as $index => $chapter) {
            if (!in_array($chapter['subchapter'], [0, 1], true)) {
                throw new \invalid_parameter_exception("chapters[{$index}].subchapter must be 0 or 1");
            }
        }

        $coursecontext = \context_course::instance($params['courseid'], IGNORE_MISSING);
        // Only a Book this plugin made: the app must not be able to overwrite any other one.
        $made = $DB->record_exists('local_lms_bridge_exports', [
            'cmid' => $params['cmid'], 'courseid' => $params['courseid'], 'kind' => 'book',
        ]);
        $cm = $coursecontext && $made ? get_coursemodule_from_id('book', $params['cmid'], $params['courseid']) : false;
        if (!$cm || $cm->deletioninprogress) {
            throw new \moodle_exception('publishactivitymissing', 'local_lms_bridge');
        }
        self::validate_context($coursecontext);
        \local_lms_bridge\course_access::require_author($params['actorid'], $coursecontext);
        $context = \context_module::instance($cm->id);
        require_capability('mod/book:edit', $context, $params['actorid']);

        $lock = \core\lock\lock_config::get_lock_factory('local_lms_bridge_activity')->get_lock("update-{$cm->id}", 10);
        if (!$lock) {
            throw new \moodle_exception('locktimeout');
        }
        try {
            $transaction = $DB->start_delegated_transaction();
            $book = $DB->get_record('book', ['id' => $cm->instance], '*', MUST_EXIST);
            if (book_chapters::changed_in_moodle($book->id)) {
                throw new \moodle_exception('bookchanged', 'local_lms_bridge');
            }
            book_chapters::write($book, $context, $params['chapters']);
            $DB->update_record('book', ['id' => $book->id, 'revision' => $book->revision + 1, 'timemodified' => time()]);
            $transaction->allow_commit();
        } catch (\Throwable $e) {
            if (isset($transaction) && !$transaction->is_disposed()) {
                $transaction->rollback($e);
            }
            throw $e;
        } finally {
            $lock->release();
        }
        return (int) $cm->id;
    }
}
