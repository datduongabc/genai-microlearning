<?php
namespace local_lms_bridge\external;

defined('MOODLE_INTERNAL') || die();

use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_multiple_structure;
use core_external\external_single_structure;
use core_external\external_value;
use mod_quiz\quiz_attempt;

/** Read finished attempts for quizzes exported by the bridge. */
class quiz_results extends external_api {
    public static function execute_parameters(): external_function_parameters {
        return new external_function_parameters([
            'users' => new external_multiple_structure(new external_single_structure([
                'userid' => new external_value(PARAM_INT, 'Moodle user ID'),
                'aftertime' => new external_value(PARAM_INT, 'Last modification timestamp read'),
                'afterid' => new external_value(PARAM_INT, 'Last attempt ID read at that timestamp'),
            ])),
            'limit' => new external_value(PARAM_INT, 'Maximum attempts', VALUE_DEFAULT, 200),
        ]);
    }

    public static function execute_returns(): external_single_structure {
        return new external_single_structure([
            'attempts' => new external_multiple_structure(new external_single_structure([
                'attemptid' => new external_value(PARAM_INT, 'Moodle attempt ID'),
                'userid' => new external_value(PARAM_INT, 'Moodle user ID'),
                'number' => new external_value(PARAM_INT, 'Attempt number in the quiz'),
                'timefinish' => new external_value(PARAM_INT, 'Finish timestamp'),
                'timemodified' => new external_value(PARAM_INT, 'Modification timestamp'),
                'questions' => new external_multiple_structure(new external_single_structure([
                    'idnumber' => new external_value(PARAM_RAW, 'Published question key'),
                    'correct' => new external_value(PARAM_BOOL, 'Whether the answer received full credit'),
                    'choice' => new external_value(PARAM_INT, 'Original choice index or -1'),
                ])),
            ])),
            'more' => new external_value(PARAM_BOOL, 'Whether there are more attempts'),
        ]);
    }

    public static function execute(array $users, int $limit = 200): array {
        global $CFG, $DB;
        require_once($CFG->dirroot . '/mod/quiz/locallib.php');

        $params = self::validate_parameters(self::execute_parameters(), ['users' => $users, 'limit' => $limit]);
        $context = \context_system::instance();
        self::validate_context($context);
        require_capability('local/lms_bridge:use', $context);
        require_capability('mod/quiz:viewreports', $context);

        $limit = $params['limit'];
        if (!$params['users'] || count($params['users']) > 200 || $limit < 1 || $limit > 500) {
            throw new \invalid_parameter_exception('Expected 1 to 200 users and a limit from 1 to 500');
        }

        $cursors = [];
        $bindings = ['state' => quiz_attempt::FINISHED, 'quiz' => 'quiz',
            'practice' => 'immediatefeedback', 'deferred' => 'deferredfeedback'];
        foreach ($params['users'] as $i => $user) {
            $cursors[] = "(a.userid = :u{$i} AND (a.timemodified > :t{$i}
                OR (a.timemodified = :e{$i} AND a.id > :a{$i})))";
            $bindings += ["u{$i}" => $user['userid'], "t{$i}" => $user['aftertime'],
                "e{$i}" => $user['aftertime'], "a{$i}" => $user['afterid']];
        }
        $due = implode(' OR ', $cursors);
        // Order before applying the limit so each user's results form a prefix of their due attempts.
        $rows = $DB->get_records_sql(
            "SELECT a.id, a.userid, a.attempt, a.timefinish, a.timemodified
               FROM {quiz_attempts} a
               JOIN {user} u ON u.id = a.userid AND u.deleted = 0
              WHERE a.preview = 0 AND a.state = :state AND ($due)
                AND EXISTS (
                    SELECT 1
                      FROM {local_lms_bridge_exports} e
                      JOIN {course_modules} cm ON cm.id = e.cmid AND cm.course = e.courseid
                      JOIN {modules} m ON m.id = cm.module AND m.name = :quiz
                     WHERE cm.instance = a.quiz AND cm.deletioninprogress = 0 AND e.kind IN (:practice, :deferred)
                )
              ORDER BY a.userid, a.timemodified, a.id",
            $bindings,
            0,
            $limit + 1
        );

        $results = [];
        $versions = [];
        foreach (array_slice($rows, 0, $limit) as $row) {
            try {
                $attempt = quiz_attempt::create($row->id);
            } catch (\dml_missing_record_exception $e) {
                // The attempt or its quiz may have been deleted since the page query.
                continue;
            }
            $results[] = [
                'attemptid' => (int) $row->id,
                'userid' => (int) $row->userid,
                'number' => (int) $row->attempt,
                'timefinish' => (int) $row->timefinish,
                'timemodified' => (int) $row->timemodified,
                'questions' => self::questions($attempt, $versions),
            ];
        }
        return ['attempts' => $results, 'more' => count($rows) > $limit];
    }

    private static function questions(quiz_attempt $attempt, array &$versions): array {
        global $DB;
        $questions = [];
        $unknown = [];
        foreach ($attempt->get_slots() as $slot) {
            $qa = $attempt->get_question_attempt($slot);
            $questions[] = $qa;
            $id = $qa->get_question_id();
            if (!array_key_exists($id, $versions)) {
                $unknown[$id] = $id;
            }
        }
        if ($unknown) {
            [$insql, $params] = $DB->get_in_or_equal($unknown);
            $versions += $DB->get_records_sql(
                "SELECT qv.questionid, qv.version, qbe.idnumber
                   FROM {question_versions} qv
                   JOIN {question_bank_entries} qbe ON qbe.id = qv.questionbankentryid
                  WHERE qv.questionid $insql AND qbe.idnumber IS NOT NULL AND qbe.idnumber <> ''",
                $params
            );
            $versions += array_fill_keys($unknown, null);
        }

        $results = [];
        foreach ($questions as $qa) {
            $version = $versions[$qa->get_question_id()];
            if ($version === null) {
                continue;
            }
            $fraction = $qa->get_fraction();
            $gaveup = $qa->get_state()->is_gave_up();
            if ($fraction === null && !$gaveup) {
                continue;
            }

            $choice = -1;
            $question = $qa->get_question();
            if (!$gaveup && (int) $version->version === 1 && $question instanceof \qtype_multichoice_single_question) {
                $order = $question->get_order($qa);
                $response = $question->get_response($qa);
                if (isset($order[$response])) {
                    $chosen = $order[$response];
                    // The attempt order holds answer IDs. Insertion order is ascending answer ID.
                    sort($order, SORT_NUMERIC);
                    $choice = array_search($chosen, $order, true);
                }
            }
            $results[] = ['idnumber' => $version->idnumber, 'correct' => !$gaveup && $fraction >= 0.999, 'choice' => $choice];
        }
        return $results;
    }
}
