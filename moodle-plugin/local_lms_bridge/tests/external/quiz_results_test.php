<?php
namespace local_lms_bridge\external;

use mod_quiz\quiz_attempt;
use PHPUnit\Framework\Attributes\CoversClass;

#[CoversClass(quiz_results::class)]
final class quiz_results_test extends \advanced_testcase {
    private const CHOICES = ['A', 'B', 'C', 'D', 'E', 'F'];

    private function publish(object $course, array $keys, bool $tracked = true): int {
        global $DB, $USER;
        $questions = array_map(static fn($key) => [
            'stem' => 'Pick A', 'choices' => self::CHOICES, 'correct_index' => 0, 'idnumber' => $key,
        ], $keys);
        $requestid = $bookid = '';
        if ($tracked) {
            $bookid = 'book-' . $keys[0];
            $requestid = 'quiz-' . $keys[0];
            create_book::execute($course->id, 'Book', [
                ['title' => 'Chapter', 'content' => '<p>Reading</p>', 'subchapter' => 0],
            ], $USER->id, 0, $bookid, 0);
        }
        $cmid = create_quiz::execute($course->id, 'Quiz', $questions, $USER->id, 0, 'deferredfeedback', $requestid, $bookid);
        return (int) $DB->get_field('course_modules', 'instance', ['id' => $cmid], MUST_EXIST);
    }

    private function cursor(object $user, int $aftertime = 0, int $afterid = 0): array {
        return ['userid' => $user->id, 'aftertime' => $aftertime, 'afterid' => $afterid];
    }

    public function test_reads_finished_attempts_and_maps_shuffled_choices_in_cursor_order(): void {
        global $DB;
        $this->resetAfterTest();
        $this->setAdminUser();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $student = $generator->create_and_enrol($course, 'student');
        $other = $generator->create_and_enrol($course, 'student');
        $quizid = $this->publish($course, ['right', 'wrong', 'unanswered']);
        $untracked = $this->publish($course, ['untracked'], false);
        $quizzes = $generator->get_plugin_generator('mod_quiz');

        $this->setUser($student);
        // Find an attempt whose correct and wrong response offsets both differ from creation order.
        for ($i = 0; $i < 30; $i++) {
            $first = $quizzes->create_attempt($quizid, $student->id);
            $attempt = quiz_attempt::create($first->id);
            $shuffled = true;
            foreach ([1 => 0, 2 => 1] as $slot => $index) {
                $qa = $attempt->get_question_attempt($slot);
                $order = $qa->get_question()->get_order($qa);
                $creation = $order;
                sort($creation, SORT_NUMERIC);
                $shuffled = $shuffled && $order[$index] !== $creation[$index];
            }
            if ($shuffled) {
                break;
            }
        }
        $this->assertTrue($shuffled);
        $quizzes->submit_responses($first->id, [1 => 'A', 2 => 'B'], false, true);
        $second = $quizzes->create_attempt($quizid, $student->id);
        $quizzes->submit_responses($second->id, [1 => 'B'], false, true);
        $quizzes->create_attempt($quizid, $student->id);
        $preview = $quizzes->create_attempt($quizid, $student->id);
        $quizzes->submit_responses($preview->id, [], false, true);
        $DB->set_field('quiz_attempts', 'preview', 1, ['id' => $preview->id]);
        $outside = $quizzes->create_attempt($untracked, $student->id);
        $quizzes->submit_responses($outside->id, [1 => 'A'], false, true);
        $this->setUser($other);
        $unasked = $quizzes->create_attempt($quizid, $other->id);
        $quizzes->submit_responses($unasked->id, [1 => 'A'], false, true);
        $time = time();
        foreach ([$first, $second] as $row) {
            $DB->set_field('quiz_attempts', 'timemodified', $time, ['id' => $row->id]);
        }

        $this->setAdminUser();
        $page = quiz_results::execute([$this->cursor($student)], 1);
        $this->assertTrue($page['more']);
        $this->assertEquals($first->id, $page['attempts'][0]['attemptid']);
        $this->assertSame([
            ['idnumber' => 'right', 'correct' => true, 'choice' => 0],
            ['idnumber' => 'wrong', 'correct' => false, 'choice' => 1],
            ['idnumber' => 'unanswered', 'correct' => false, 'choice' => -1],
        ], $page['attempts'][0]['questions']);
        $page = quiz_results::execute([$this->cursor($student, $time, $first->id)], 1);
        $this->assertFalse($page['more']);
        $this->assertEquals([$second->id], array_column($page['attempts'], 'attemptid'));
        $this->assertSame(['attempts' => [], 'more' => false],
            quiz_results::execute([$this->cursor($student, $time, $second->id)]));
        $this->assertEquals([$unasked->id],
            array_column(quiz_results::execute([$this->cursor($other)])['attempts'], 'attemptid'));
    }

    public function test_attempt_using_an_edited_question_has_no_original_choice(): void {
        global $DB;
        $this->resetAfterTest();
        $this->setAdminUser();
        $generator = $this->getDataGenerator();
        $course = $generator->create_course();
        $student = $generator->create_and_enrol($course, 'student');
        $quizid = $this->publish($course, ['editable']);
        $entry = $DB->get_record('question_bank_entries', ['idnumber' => 'editable'], '*', MUST_EXIST);
        $version = $DB->get_record('question_versions', ['questionbankentryid' => $entry->id], '*', MUST_EXIST);
        $original = $DB->get_record('question', ['id' => $version->questionid], '*', MUST_EXIST);
        $questions = $generator->get_plugin_generator('core_question');
        $edited = $questions->update_question($original, 'one_of_four', [
            'name' => 'Edited after publishing', 'idnumber' => 'editable', 'category' => (string) $entry->questioncategoryid,
        ]);
        $this->assertEquals(2, $edited->version);
        $this->setUser($student);
        $quizzes = $generator->get_plugin_generator('mod_quiz');
        $attempt = $quizzes->create_attempt($quizid, $student->id);
        $quizzes->submit_responses($attempt->id, [1 => 'One'], false, true);

        $this->setAdminUser();
        $results = quiz_results::execute([$this->cursor($student)]);
        $this->assertSame([['idnumber' => 'editable', 'correct' => true, 'choice' => -1]], $results['attempts'][0]['questions']);
    }

    public function test_bridge_permission_alone_cannot_read_attempts(): void {
        $this->resetAfterTest();
        $generator = $this->getDataGenerator();
        $user = $generator->create_user();
        $role = $generator->create_role();
        $context = \context_system::instance();
        assign_capability('local/lms_bridge:use', CAP_ALLOW, $role, $context->id);
        role_assign($role, $user->id, $context->id);
        $this->setUser($user);

        $this->expectException(\required_capability_exception::class);
        quiz_results::execute([$this->cursor($user)]);
    }
}
