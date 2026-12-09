<?php
namespace local_lms_bridge\external;

use PHPUnit\Framework\Attributes\CoversClass;

#[CoversClass(create_book::class)]
final class create_book_test extends \advanced_testcase {
    public function test_replaying_a_book_request_returns_the_existing_course_module(): void {
        global $CFG, $DB, $USER;
        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $chapters = [['title' => 'Chapter', 'content' => '<p>Reading</p>', 'subchapter' => 0]];
        require_once($CFG->dirroot . '/course/lib.php');
        $sections = \core_courseformat\formatactions::section($course);
        $section = $sections->create();
        $other = $sections->create();

        $first = create_book::execute($course->id, 'Book', $chapters, $USER->id, 0, 'first-book', $section->id);
        $this->assertTrue($sections->move_at(get_fast_modinfo($course)->get_section_info_by_id($section->id), $other->section));
        $retry = create_book::execute($course->id, 'Book', $chapters, $USER->id, 0, 'first-book', $section->id);
        $republication = create_book::execute($course->id, 'Book', $chapters, $USER->id, 0, 'second-book', $section->id);

        $this->assertSame($first, $retry);
        $this->assertNotSame($first, $republication);
        $this->assertEquals(2, $DB->count_records('book', ['course' => $course->id]));
        $this->assertEquals($section->id, $DB->get_field('course_modules', 'section', ['id' => $republication]));

        $this->expectException(\invalid_parameter_exception::class);
        create_book::execute($course->id, 'Book', $chapters, $USER->id, 0, 'first-book', $other->id);
    }

    public function test_replaying_a_deleted_book_stops_the_publish(): void {
        global $USER;
        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $chapters = [['title' => 'Chapter', 'content' => '<p>Reading</p>', 'subchapter' => 0]];
        $cmid = create_book::execute($course->id, 'Book', $chapters, $USER->id, 0, 'deleted-book', 0);
        \core_courseformat\formatactions::cm($course)->delete($cmid);

        $this->expectException(\moodle_exception::class);
        $this->expectExceptionMessage(get_string('publishactivitymissing', 'local_lms_bridge'));
        create_book::execute($course->id, 'Book', $chapters, $USER->id, 0, 'deleted-book', 0);
    }

    public function test_a_course_that_tracks_completion_counts_the_lesson_once_it_is_opened(): void {
        global $DB, $USER;
        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course(['enablecompletion' => 1]);
        $chapters = [['title' => 'Bai 1', 'content' => '<p>Noi dung</p>', 'subchapter' => 0]];

        $cmid = create_book::execute($course->id, 'Bai hoc', $chapters, $USER->id);

        $cm = $DB->get_record('course_modules', ['id' => $cmid], '*', MUST_EXIST);
        $this->assertEquals(COMPLETION_TRACKING_AUTOMATIC, $cm->completion);
        $this->assertEquals(COMPLETION_VIEW_REQUIRED, $cm->completionview);
        $this->assertEquals(1, $DB->count_records('book_chapters', ['bookid' => $cm->instance]));
    }

    public function test_a_chapter_the_database_refuses_leaves_no_book_behind(): void {
        global $DB, $USER;
        $this->resetAfterTest();
        // The bridge's rollback must be the outermost transaction, as in a web service call, not the test's wrapper.
        $this->preventResetByRollback();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $sectionid = (int) $DB->get_field('course_sections', 'id', ['course' => $course->id, 'section' => 0], MUST_EXIST);
        $bookcount = $DB->count_records('book');
        $modulecount = $DB->count_records('course_modules');
        // A title longer than the 1333 characters of book_chapters.title fails after the book exists.
        $chapters = [
            ['title' => 'Bai 1', 'content' => '<p>Mot</p>', 'subchapter' => 0],
            ['title' => str_repeat('x', 1400), 'content' => '<p>Hai</p>', 'subchapter' => 0],
        ];

        try {
            create_book::execute($course->id, 'Bai hoc', $chapters, $USER->id, 0, 'failed-book', $sectionid);
            $this->fail('A chapter title over 1333 characters was accepted');
        } catch (\dml_exception $exception) {
            $this->assertEquals($bookcount, $DB->count_records('book'));
            $this->assertEquals($modulecount, $DB->count_records('course_modules'));
        }
        $retrycourse = $this->getDataGenerator()->create_course();
        $retrysection = (int) $DB->get_field('course_sections', 'id', ['course' => $retrycourse->id, 'section' => 0], MUST_EXIST);
        $cmid = create_book::execute($retrycourse->id, 'Bai hoc', [$chapters[0]], $USER->id, 0, 'failed-book', $retrysection);
        $this->assertTrue($DB->record_exists('course_modules', ['id' => $cmid]));
    }

    public function test_chapter_html_is_sanitized_before_storage(): void {
        global $DB, $USER;
        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $chapters = [[
            'title' => 'Safe title',
            'content' => '<p>Safe body</p><script>alert(1)</script><img src="x" onerror="alert(2)">',
            'subchapter' => 0,
        ]];

        $cmid = create_book::execute($course->id, 'Sanitized Book', $chapters, $USER->id);
        $cm = $DB->get_record('course_modules', ['id' => $cmid], '*', MUST_EXIST);
        $chapter = $DB->get_record('book_chapters', ['bookid' => $cm->instance], '*', MUST_EXIST);

        $this->assertStringContainsString('<p>Safe body</p>', $chapter->content);
        $this->assertStringNotContainsString('<script', strtolower($chapter->content));
        $this->assertStringNotContainsString('onerror', strtolower($chapter->content));
    }

    public function test_rejects_site_course_negative_section_and_invalid_subchapter(): void {
        global $USER;
        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $validchapters = [['title' => 'Ch 1', 'content' => '<p>Hi</p>', 'subchapter' => 0]];

        // Site home course (SITEID) must be rejected.
        try {
            create_book::execute(SITEID, 'Home Book', $validchapters, $USER->id);
            $this->fail('SITEID was accepted');
        } catch (\invalid_parameter_exception $e) {
            $this->assertNotEmpty($e->getMessage());
        }

        // Negative sectionnum must be rejected.
        try {
            create_book::execute($course->id, 'Neg Section', $validchapters, $USER->id, -1);
            $this->fail('Negative sectionnum was accepted');
        } catch (\invalid_parameter_exception $e) {
            $this->assertNotEmpty($e->getMessage());
        }

        // Subchapter outside {0, 1} must be rejected.
        foreach ([-1, 2] as $badsubchapter) {
            try {
                create_book::execute(
                    $course->id,
                    'Bad Subchapter',
                    [['title' => 'Ch 1', 'content' => '<p>Hi</p>', 'subchapter' => $badsubchapter]],
                    $USER->id
                );
                $this->fail("subchapter={$badsubchapter} was accepted");
            } catch (\invalid_parameter_exception $e) {
                $this->assertNotEmpty($e->getMessage());
            }
        }
    }
}
