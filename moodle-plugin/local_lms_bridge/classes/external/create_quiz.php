<?php
namespace local_lms_bridge\external;

defined('MOODLE_INTERNAL') || die();

use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_multiple_structure;
use core_external\external_single_structure;
use core_external\external_value;

/**
 * Tao mot Quiz roi them cac cau hoi nhieu lua chon.
 *
 * Giong mod_book, mod_quiz khong co ham web service dang ghi, nen phai dung
 * add_moduleinfo() cong voi API ngan hang cau hoi.
 */
class create_quiz extends external_api {

    /** Hanh vi lam bai duoc phep: Quiz cham cuoi bai, Practice phan hoi ngay. */
    const BEHAVIOURS = ['deferredfeedback', 'immediatefeedback'];

    public static function execute_parameters(): external_function_parameters {
        return new external_function_parameters([
            'courseid'  => new external_value(PARAM_INT, 'Ma khoa hoc trong Moodle'),
            'name'      => new external_value(PARAM_TEXT, 'Ten cua quiz'),
            'questions' => new external_multiple_structure(
                new external_single_structure([
                    'stem'    => new external_value(PARAM_RAW, 'De bai'),
                    'choices' => new external_multiple_structure(
                        new external_value(PARAM_RAW, 'Mot phuong an')
                    ),
                    'correct_index' => new external_value(PARAM_INT, 'Vi tri dap an dung, tinh tu 0'),
                    'idnumber' => new external_value(PARAM_RAW, 'Stable published question key', VALUE_DEFAULT, ''),
                    'explanation'   => new external_value(PARAM_RAW, 'Giai thich', VALUE_DEFAULT, ''),
                ])
            ),
            'actorid' => new external_value(PARAM_INT, 'Linked Moodle user whose capability authorizes this write'),
            'sectionnum' => new external_value(PARAM_INT, 'Muc trong khoa hoc', VALUE_DEFAULT, 0),
            'behaviour'  => new external_value(
                PARAM_ALPHA,
                'Hanh vi cau hoi (preferredbehaviour): deferredfeedback hoac immediatefeedback',
                VALUE_DEFAULT,
                'deferredfeedback'
            ),
            'requestid' => new external_value(PARAM_ALPHANUMEXT, 'Stable key for retries', VALUE_DEFAULT, ''),
            'bookrequestid' => new external_value(PARAM_ALPHANUMEXT, 'Book request in the same section', VALUE_DEFAULT, ''),
        ]);
    }

    public static function execute_returns(): external_value {
        return new external_value(PARAM_INT, 'Ma course module cua quiz vua tao');
    }

    public static function execute(int $courseid, string $name, array $questions, int $actorid, int $sectionnum = 0,
            string $behaviour = 'deferredfeedback', string $requestid = '', string $bookrequestid = ''): int {
        global $CFG, $DB;
        require_once($CFG->dirroot . '/course/modlib.php');
        require_once($CFG->dirroot . '/question/engine/bank.php');
        require_once($CFG->dirroot . '/mod/quiz/locallib.php');

        $params = self::validate_parameters(self::execute_parameters(), [
            'actorid' => $actorid,
            'courseid'   => $courseid,
            'name'       => $name,
            'questions'  => $questions,
            'sectionnum' => $sectionnum,
            'behaviour'  => $behaviour,
            'requestid' => $requestid,
            'bookrequestid' => $bookrequestid,
        ]);

        require_capability('local/lms_bridge:use', \context_system::instance());

        if (!in_array($params['behaviour'], self::BEHAVIOURS, true)) {
            throw new \invalid_parameter_exception(
                'behaviour phai la mot trong: ' . implode(', ', self::BEHAVIOURS)
            );
        }
        if ($params['courseid'] == SITEID) {
            throw new \invalid_parameter_exception('courseid must not be the site course');
        }
        if ($params['sectionnum'] < 0) {
            throw new \invalid_parameter_exception('sectionnum must be non-negative');
        }
        if (($params['bookrequestid'] === '') !== ($params['requestid'] === '')) {
            throw new \invalid_parameter_exception('requestid and bookrequestid must be given together');
        }
        if (empty($params['questions'])) {
            throw new \invalid_parameter_exception('questions must not be empty');
        }
        $idnumbers = [];
        foreach ($params['questions'] as $index => $question) {
            $idnumber = $question['idnumber'];
            if ($idnumber !== '') {
                if (\core_text::strlen($idnumber) > 100 || isset($idnumbers[$idnumber])) {
                    throw new \invalid_parameter_exception("questions[{$index}].idnumber must be unique and at most 100 characters");
                }
                $idnumbers[$idnumber] = true;
            }
            $choices = array_values($question['choices']);
            if (count($choices) < 2) {
                throw new \invalid_parameter_exception("questions[{$index}].choices must contain at least 2 items");
            }
            if ($question['correct_index'] < 0 || $question['correct_index'] >= count($choices)) {
                throw new \invalid_parameter_exception("questions[{$index}].correct_index is out of range");
            }
        }

        $course = get_course($params['courseid']);
        $context = \context_course::instance($course->id);
        self::validate_context($context);
        \local_lms_bridge\course_access::require_author($params['actorid'], $context);
        require_capability('mod/quiz:addinstance', $context, $params['actorid']);
        require_capability('moodle/question:add', $context, $params['actorid']);

        $module = $DB->get_record('modules', ['name' => 'quiz'], '*', MUST_EXIST);
        return \local_lms_bridge\activity_requests::create(
            $params['behaviour'], $params, fn(int $sectionnum) => self::create($course, $module, $params, $sectionnum)
        );
    }

    private static function create(\stdClass $course, \stdClass $module, array $params, int $sectionnum): int {
        global $DB;

        $data = new \stdClass();
        $data->course = $course->id;
        $data->module = $module->id;
        $data->modulename = 'quiz';
        $data->section = $sectionnum;
        $data->visible = 1;
        // Cac truong bieu mau luon co khi tao qua giao dien; add_moduleinfo() va
        // mod_quiz doc thang chung nen thieu se sinh canh bao "Undefined property".
        $data->cmidnumber = '';
        $data->timeopen = 0;
        $data->timeclose = 0;
        $data->decimalpoints = 2;
        $data->questiondecimalpoints = -1;
        $data->name = $params['name'];
        $data->intro = '';
        $data->introformat = FORMAT_HTML;
        $data->grade = 10;
        $data->questionsperpage = 1;
        // Moodle only shuffles when the quiz and the question both allow it.
        $data->shuffleanswers = 1;
        $data->preferredbehaviour = $params['behaviour'];
        $data->correctnessduring = $params['behaviour'] === 'immediatefeedback';
        $data->generalfeedbackduring = $params['behaviour'] === 'immediatefeedback';
        // Once handed in, the learner sees the marks, what was right and why, as with Moodle's own defaults.
        // These are form fields: left out, Moodle stores "no" and answers "Review not permitted".
        foreach (['attempt', 'correctness', 'maxmarks', 'marks', 'specificfeedback', 'generalfeedback', 'rightanswer',
                'overallfeedback'] as $shown) {
            foreach (['immediately', 'open', 'closed'] as $when) {
                $data->{$shown . $when} = 1;
            }
        }
        // Cot password cua mdl_quiz khong cho phep null, va mod_quiz lay gia tri
        // tu truong bieu mau ten quizpassword roi moi gan sang cot password
        // (mod/quiz/lib.php). Dat thang $data->password se bi ghi de bang null.
        $data->quizpassword = '';
        // So a course that tracks completion can count this activity, and a badge or certificate
        // can follow it (Enroll, Learn, Test, Certificate), without the lecturer editing each one.
        // The Quiz is done when passed at half marks; the Practice when it has a grade at all.
        // Moodle ignores these when the course does not track completion.
        $data->completion = COMPLETION_TRACKING_AUTOMATIC;
        $data->completionview = 0;
        $data->completionexpected = 0;
        $data->completionusegrade = 1;
        $data->completionpassgrade = $params['behaviour'] === 'deferredfeedback' ? 1 : 0;
        $data->gradepass = $params['behaviour'] === 'deferredfeedback' ? $data->grade / 2 : 0;

        $moduleinfo = add_moduleinfo($data, $course);
        $quiz = $DB->get_record('quiz', ['id' => $moduleinfo->instance], '*', MUST_EXIST);

        // Moodle 5.x chuyen ngan hang cau hoi thanh mot mo-dun rieng (mod_qbank):
        // cau hoi khong con nam trong context cua khoa hoc ma nam trong context
        // cua mo-dun ngan hang. Lay mo-dun mac dinh cua khoa hoc, tao neu chua co.
        $bank = \core_question\local\bank\question_bank_helper::get_default_open_instance_system_type($course, true);
        $bankcontext = \context_module::instance($bank->id);
        $category = question_get_default_category($bankcontext->id, true);
        $qtypeobj = \question_bank::get_qtype('multichoice');

        foreach ($params['questions'] as $index => $question) {
            $form = new \stdClass();
            // Moodle doi dang "idcategory,idcontext" chu khong phai mot so.
            $form->category = $category->id . ',' . $bankcontext->id;
            $form->name = $params['name'] . ' Q' . ($index + 1);
            $form->questiontext = ['text' => clean_text($question['stem'], FORMAT_HTML), 'format' => FORMAT_HTML];
            $form->generalfeedback = ['text' => clean_text($question['explanation'], FORMAT_HTML), 'format' => FORMAT_HTML];
            $form->defaultmark = 1;
            $form->penalty = 0;
            // single = 1: dung mot dap an dung, khop voi cach he thong sinh cau hoi.
            $form->single = 1;
            $form->shuffleanswers = 1;
            $form->answernumbering = 'abc';
            $form->showstandardinstruction = 0;
            if ($question['idnumber'] !== '') {
                $form->idnumber = $question['idnumber'];
            }
            $form->qtype = 'multichoice';
            // Ba truong phan hoi nay bat buoc phai co: cac cot *format tuong ung
            // trong mdl_qtype_multichoice_options khong cho phep null. De rong vi
            // loi giai thich da nam o generalfeedback.
            foreach (['correctfeedback', 'partiallycorrectfeedback', 'incorrectfeedback'] as $truong) {
                $form->{$truong} = ['text' => '', 'format' => FORMAT_HTML];
            }

            foreach (array_values($question['choices']) as $i => $choice) {
                $form->answer[$i] = ['text' => clean_text($choice, FORMAT_HTML), 'format' => FORMAT_HTML];
                $form->fraction[$i] = ($i === $question['correct_index']) ? 1.0 : 0.0;
                $form->feedback[$i] = ['text' => '', 'format' => FORMAT_HTML];
            }

            $created = new \stdClass();
            $created->category = $category->id;
            $created->qtype = 'multichoice';
            $created->createdby = $params['actorid'];
            $created = $qtypeobj->save_question($created, $form);
            $entryid = $DB->get_field('question_versions', 'questionbankentryid', ['questionid' => $created->id], MUST_EXIST);
            if (isset($form->idnumber) &&
                    $DB->get_field('question_bank_entries', 'idnumber', ['id' => $entryid], MUST_EXIST) !== $form->idnumber) {
                throw new \invalid_parameter_exception('Question idnumber is already used in this category');
            }
            // save_question() overwrites createdby, modifiedby, and question_bank_entries.ownerid with $USER->id.
            if ((int) $created->createdby !== $params['actorid']) {
                $DB->update_record('question', (object) [
                    'id' => $created->id,
                    'createdby' => $params['actorid'],
                    'modifiedby' => $params['actorid'],
                ]);
                $DB->set_field('question_bank_entries', 'ownerid', $params['actorid'], ['id' => $entryid]);
            }

            quiz_add_quiz_question($created->id, $quiz);
        }

        \mod_quiz\quiz_settings::create($quiz->id)->get_grade_calculator()->recompute_quiz_sumgrades();

        return (int) $moduleinfo->coursemodule;
    }
}
