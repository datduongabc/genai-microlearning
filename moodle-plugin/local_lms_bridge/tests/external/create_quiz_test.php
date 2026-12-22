<?php
namespace local_lms_bridge\external;

use mod_quiz\question\display_options;
use PHPUnit\Framework\Attributes\CoversClass;

#[CoversClass(create_quiz::class)]
final class create_quiz_test extends \advanced_testcase {
    public function test_replaying_practice_and_quiz_requests_reuses_their_own_course_modules(): void {
        global $DB, $USER;
        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $questions = [['stem' => 'Q?', 'choices' => ['A', 'B'], 'correct_index' => 0]];
        $chapters = [['title' => 'Chapter', 'content' => '<p>Reading</p>', 'subchapter' => 0]];
        $sections = \core_courseformat\formatactions::section($course);
        $sections->create();
        $book = create_book::execute($course->id, 'Book', $chapters, $USER->id, 0, 'attempt-book', 0);
        $sectionid = $DB->get_field('course_modules', 'section', ['id' => $book], MUST_EXIST);
        $section = get_fast_modinfo($course)->get_section_info_by_id($sectionid);
        $this->assertTrue($sections->move_at($section, 1));
        $this->assertSame($book, create_book::execute($course->id, 'Book', $chapters, $USER->id, 0, 'attempt-book', 0));
        $cmids = [];

        foreach (['immediatefeedback' => 'practice', 'deferredfeedback' => 'quiz'] as $behaviour => $part) {
            $cmids[$part] = create_quiz::execute($course->id, $part, $questions, $USER->id, 0, $behaviour, $part, 'attempt-book');
            $retry = create_quiz::execute($course->id, $part, $questions, $USER->id, 0, $behaviour, $part, 'attempt-book');
            $this->assertSame($cmids[$part], $retry);
            $this->assertEquals($sectionid, $DB->get_field('course_modules', 'section', ['id' => $retry]));
        }

        $this->assertNotSame($cmids['practice'], $cmids['quiz']);
        $this->assertEquals(2, $DB->count_records('quiz', ['course' => $course->id]));

        foreach (['immediatefeedback' => 'practice', 'deferredfeedback' => 'quiz'] as $behaviour => $part) {
            \core_courseformat\formatactions::cm($course)->delete($cmids[$part]);
            try {
                create_book::execute($course->id, 'Book', $chapters, $USER->id, 0, 'attempt-book', 0, [$book, $cmids[$part]]);
                $this->fail('A deleted acknowledged activity was accepted');
            } catch (\moodle_exception $error) {
                $this->assertSame('publishactivitymissing', $error->errorcode);
            }
            try {
                create_quiz::execute($course->id, $part, $questions, $USER->id, 0, $behaviour, $part, 'attempt-book');
                $this->fail('A deleted activity was returned on replay');
            } catch (\moodle_exception $error) {
                $this->assertSame('publishactivitymissing', $error->errorcode);
            }
        }
        $this->assertSame(0, $DB->count_records('quiz', ['course' => $course->id]));
    }

    public function test_stores_idnumber_and_rejects_a_collision_in_the_question_bank(): void {
        global $DB, $USER;
        $this->resetAfterTest();
        $this->preventResetByRollback();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $question = ['stem' => 'Q?', 'choices' => ['A', 'B'], 'correct_index' => 0, 'idnumber' => 'published-key'];
        create_quiz::execute($course->id, 'Quiz', [$question], $USER->id);
        $this->assertTrue($DB->record_exists('question_bank_entries', ['idnumber' => 'published-key']));

        try {
            create_quiz::execute($course->id, 'Other quiz', [$question], $USER->id);
            $this->fail('An existing idnumber was accepted');
        } catch (\invalid_parameter_exception $error) {
            $this->assertStringContainsString('idnumber', $error->getMessage());
        }
        $this->assertEquals(1, $DB->count_records('quiz', ['course' => $course->id]));
    }

    public function test_rejects_long_and_duplicate_idnumbers_before_creating_a_quiz(): void {
        global $DB, $USER;
        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $question = ['stem' => 'Q?', 'choices' => ['A', 'B'], 'correct_index' => 0];
        foreach ([str_repeat('ấ', 101), 'duplicate'] as $idnumber) {
            try {
                create_quiz::execute($course->id, 'Quiz', [
                    $question + ['idnumber' => 'duplicate'], $question + ['idnumber' => $idnumber],
                ], $USER->id);
                $this->fail('An invalid idnumber was accepted');
            } catch (\invalid_parameter_exception $error) {
                $this->assertStringContainsString('idnumber', $error->getMessage());
            }
            $this->assertFalse($DB->record_exists('quiz', ['course' => $course->id]));
        }
    }

    public function test_creation_persists_behaviour_and_during_attempt_feedback(): void {
        global $DB, $USER;
        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $questions = [[
            'stem' => 'Which answer is correct?',
            'choices' => ['Wrong', 'Right'],
            'correct_index' => 1,
            'explanation' => 'The second answer is correct because of the explanation.',
        ]];

        foreach ([null, 'deferredfeedback', 'immediatefeedback'] as $index => $behaviour) {
            $name = 'Boundary ' . $index;
            $cmid = $behaviour === null
                ? create_quiz::execute($course->id, $name, $questions, $USER->id)
                : create_quiz::execute($course->id, $name, $questions, $USER->id, 0, $behaviour);
            $cm = get_coursemodule_from_id('quiz', $cmid, $course->id, false, MUST_EXIST);
            $quiz = $DB->get_record('quiz', ['id' => $cm->instance], '*', MUST_EXIST);
            $this->assertSame($behaviour ?? 'deferredfeedback', $quiz->preferredbehaviour);
            $this->assertEquals(1, $DB->count_records('quiz_slots', ['quizid' => $quiz->id]));
            $this->assertEquals(1, $quiz->sumgrades);
            $question = $DB->get_record('question', ['name' => $name . ' Q1'], '*', MUST_EXIST);
            $this->assertSame($questions[0]['explanation'], $question->generalfeedback);
            $options = display_options::make_from_quiz($quiz, display_options::DURING);
            $visibility = $behaviour === 'immediatefeedback' ? display_options::VISIBLE : display_options::HIDDEN;
            $this->assertSame($visibility, $options->correctness);
            $this->assertSame($visibility, $options->generalfeedback);
            foreach ([display_options::IMMEDIATELY_AFTER, display_options::LATER_WHILE_OPEN, display_options::AFTER_CLOSE] as $when) {
                $after = display_options::make_from_quiz($quiz, $when);
                $this->assertTrue((bool) $after->attempt);
                $this->assertSame(display_options::MARK_AND_MAX, $after->marks);
                foreach (['correctness', 'rightanswer', 'generalfeedback'] as $shown) {
                    $this->assertSame(display_options::VISIBLE, $after->$shown);
                }
            }
        }
    }

    public function test_a_course_that_tracks_completion_counts_the_quiz_when_passed_and_the_practice_when_graded(): void {
        global $CFG, $DB, $USER;
        require_once($CFG->libdir . '/gradelib.php');
        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course(['enablecompletion' => 1]);
        $questions = [['stem' => 'Q?', 'choices' => ['A', 'B'], 'correct_index' => 0, 'explanation' => '']];

        foreach (['deferredfeedback' => [1, 5.0], 'immediatefeedback' => [0, 0.0]] as $behaviour => [$pass, $gradepass]) {
            $cmid = create_quiz::execute($course->id, $behaviour, $questions, $USER->id, 0, $behaviour);
            $cm = $DB->get_record('course_modules', ['id' => $cmid], '*', MUST_EXIST);
            $this->assertEquals(COMPLETION_TRACKING_AUTOMATIC, $cm->completion);
            $this->assertEquals(0, $cm->completiongradeitemnumber);
            $this->assertEquals($pass, $cm->completionpassgrade);
            $item = \grade_item::fetch(['itemtype' => 'mod', 'itemmodule' => 'quiz', 'iteminstance' => $cm->instance,
                'courseid' => $course->id]);
            $this->assertEquals($gradepass, (float) $item->gradepass);
        }
    }

    public function test_a_course_without_completion_tracking_gets_none(): void {
        global $DB, $USER;
        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course(['enablecompletion' => 0]);
        $questions = [['stem' => 'Q?', 'choices' => ['A', 'B'], 'correct_index' => 0, 'explanation' => '']];

        $cmid = create_quiz::execute($course->id, 'Quiz', $questions, $USER->id);

        $this->assertEquals(COMPLETION_TRACKING_NONE, $DB->get_field('course_modules', 'completion', ['id' => $cmid]));
    }

    public function test_external_parameter_default_is_deferred_feedback(): void {
        $params = create_quiz::validate_parameters(create_quiz::execute_parameters(), [
            'courseid' => 1,
            'name' => 'Quiz',
            'actorid' => 2,
            'questions' => [],
        ]);
        $this->assertSame('deferredfeedback', $params['behaviour']);
    }

    public function test_unknown_behaviour_is_rejected_before_creating_an_activity(): void {
        global $DB, $USER;
        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $quizcount = $DB->count_records('quiz');
        $modulecount = $DB->count_records('course_modules');

        try {
            create_quiz::execute($course->id, 'Invalid', [], $USER->id, 0, 'interactive');
            $this->fail('Unsupported behaviour was accepted');
        } catch (\invalid_parameter_exception $exception) {
            $this->assertEquals($quizcount, $DB->count_records('quiz'));
            $this->assertEquals($modulecount, $DB->count_records('course_modules'));
        }
    }

    public function test_a_question_moodle_refuses_leaves_no_quiz_behind(): void {
        global $DB, $USER;
        $this->resetAfterTest();
        // The bridge's rollback must be the outermost transaction, as in a web service call, not the test's wrapper.
        $this->preventResetByRollback();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $quizcount = $DB->count_records('quiz');
        $modulecount = $DB->count_records('course_modules');
        // The second question marks a blank choice as the correct answer, which Moodle refuses after the quiz and Q1 exist.
        $questions = [
            ['stem' => 'Q1?', 'choices' => ['A', 'B'], 'correct_index' => 0, 'explanation' => ''],
            ['stem' => 'Q2?', 'choices' => ['A', '   '], 'correct_index' => 1, 'explanation' => ''],
        ];

        try {
            create_quiz::execute($course->id, 'Half', $questions, $USER->id);
            $this->fail('A question Moodle refuses was accepted');
        } catch (\moodle_exception $exception) {
            // A retry from the app creates the quiz again, so a half-made one must not stay visible to students.
            $this->assertEquals($quizcount, $DB->count_records('quiz'));
            $this->assertEquals($modulecount, $DB->count_records('course_modules'));
        }
    }

    public function test_question_html_is_sanitized_and_attributed_to_actor(): void {
        global $DB;
        $this->resetAfterTest();
        $this->setAdminUser();
        $teacher = $this->getDataGenerator()->create_user();
        $course = $this->getDataGenerator()->create_course();
        $teacherrole = $DB->get_field('role', 'id', ['shortname' => 'editingteacher'], MUST_EXIST);
        $this->getDataGenerator()->enrol_user($teacher->id, $course->id, $teacherrole);

        $questions = [[
            'stem' => '<p>Stem</p><script>alert(1)</script>',
            'choices' => [
                '<p>Wrong</p><img src="x" onerror="alert(2)">',
                '<p>Right</p><a href="javascript:alert(3)">link</a>',
            ],
            'correct_index' => 1,
            'explanation' => '<p>Why</p><script>alert(4)</script>',
        ]];

        create_quiz::execute($course->id, 'Sanitized Quiz', $questions, $teacher->id);
        $question = $DB->get_record('question', ['name' => 'Sanitized Quiz Q1'], '*', MUST_EXIST);
        $this->assertEquals($teacher->id, (int) $question->createdby);
        $this->assertStringContainsString('<p>Stem</p>', $question->questiontext);
        $this->assertStringNotContainsString('<script', strtolower($question->questiontext));
        $this->assertStringContainsString('<p>Why</p>', $question->generalfeedback);
        $this->assertStringNotContainsString('<script', strtolower($question->generalfeedback));

        $answers = array_values($DB->get_records('question_answers', ['question' => $question->id], 'id ASC'));
        $this->assertCount(2, $answers);
        $this->assertStringNotContainsString('onerror', strtolower($answers[0]->answer));
        $this->assertStringNotContainsString('javascript:', strtolower($answers[1]->answer));
    }

    public function test_rejects_invalid_quiz_boundaries(): void {
        global $USER;
        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $valid = [['stem' => 'Q?', 'choices' => ['A', 'B'], 'correct_index' => 0, 'explanation' => '']];

        $cases = [
            'SITEID' => [SITEID, $valid, 0],
            'negative sectionnum' => [$course->id, $valid, -1],
            'empty questions' => [$course->id, [], 0],
            'fewer than 2 choices' => [$course->id, [['stem' => 'Q?', 'choices' => ['Only'], 'correct_index' => 0, 'explanation' => '']], 0],
            'negative correct_index' => [$course->id, [['stem' => 'Q?', 'choices' => ['A', 'B'], 'correct_index' => -1, 'explanation' => '']], 0],
            'out-of-range correct_index' => [$course->id, [['stem' => 'Q?', 'choices' => ['A', 'B'], 'correct_index' => 2, 'explanation' => '']], 0],
        ];

        foreach ($cases as $label => [$cid, $qs, $sec]) {
            try {
                create_quiz::execute($cid, 'Bad ' . $label, $qs, $USER->id, $sec);
                $this->fail("Case '{$label}' was accepted");
            } catch (\invalid_parameter_exception $e) {
                $this->assertNotEmpty($e->getMessage());
            }
        }
    }
}
