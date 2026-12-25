<?php
namespace local_lms_bridge\external;

use PHPUnit\Framework\Attributes\CoversClass;

#[CoversClass(update_book::class)]
#[CoversClass(\local_lms_bridge\book_chapters::class)]
final class update_book_test extends \advanced_testcase {
    private \stdClass $course;
    private \stdClass $book;
    private int $cmid;

    private static function chapter(string $title, string $content, int $subchapter = 0): array {
        return ['title' => $title, 'content' => "<p>$content</p>", 'subchapter' => $subchapter];
    }

    private function publish(): void {
        global $DB, $USER;
        $this->resetAfterTest();
        $this->setAdminUser();
        $this->course = $this->getDataGenerator()->create_course();
        $this->cmid = create_book::execute(
            $this->course->id, 'Bai hoc', [self::chapter('Mot', 'a'), self::chapter('Hai', 'b', 1), self::chapter('Ba', 'c')],
            $USER->id, 0, 'book', 0
        );
        $this->book = $DB->get_record('book', ['course' => $this->course->id], '*', MUST_EXIST);
    }

    private function chapters(): array {
        global $DB;
        return array_values($DB->get_records('book_chapters', ['bookid' => $this->book->id], 'pagenum'));
    }

    public function test_the_same_book_gets_the_new_chapters(): void {
        global $DB, $USER;
        $this->publish();
        $before = $this->chapters();
        $new = [self::chapter('Mot', 'a'), self::chapter('Hai moi', '<script>x</script>b2', 1), self::chapter('Ba', 'c'),
            self::chapter('Bon', 'd')];

        $this->assertSame($this->cmid, update_book::execute($this->course->id, $this->cmid, $new, $USER->id));

        $after = $this->chapters();
        $this->assertSame(['Mot', 'Hai moi', 'Ba', 'Bon'], array_column($after, 'title'));
        $this->assertEquals([1, 2, 3, 4], array_column($after, 'pagenum'));
        $this->assertStringNotContainsString('<script', $after[1]->content);
        // The same rows, so a link to a chapter still opens it.
        $this->assertSame(array_column($before, 'id'), array_slice(array_column($after, 'id'), 0, 3));
        $this->assertEquals(1, $DB->count_records('book'));
        $this->assertGreaterThan($this->book->revision, $DB->get_field('book', 'revision', ['id' => $this->book->id]));

        // Shorter, and again over what the last update wrote.
        update_book::execute($this->course->id, $this->cmid, [self::chapter('Chi mot', 'z')], $USER->id);
        $this->assertSame(['Chi mot'], array_column($this->chapters(), 'title'));
    }

    public static function teacher_changes(): array {
        return [
            'edited' => [fn($db, $c) => $db->set_field('book_chapters', 'content', '<p>Cua toi</p>', ['id' => $c[1]->id])],
            'hidden' => [fn($db, $c) => $db->set_field('book_chapters', 'hidden', 1, ['id' => $c[2]->id])],
            'last one deleted' => [fn($db, $c) => $db->delete_records('book_chapters', ['id' => $c[2]->id])],
            'added' => [fn($db, $c) => $db->insert_record('book_chapters', [
                'bookid' => $c[0]->bookid, 'pagenum' => 4, 'title' => 'Them', 'content' => 'x', 'importsrc' => '',
            ])],
        ];
    }

    #[\PHPUnit\Framework\Attributes\DataProvider('teacher_changes')]
    public function test_a_book_a_teacher_changed_is_left_alone(\Closure $change): void {
        global $DB, $USER;
        $this->publish();
        $change($DB, $this->chapters());
        $before = $this->chapters();
        try {
            update_book::execute($this->course->id, $this->cmid, [self::chapter('Moi', 'x')], $USER->id);
            $this->fail('The teacher\'s change was overwritten');
        } catch (\moodle_exception $e) {
            $this->assertSame('bookchanged', $e->errorcode);
        }
        $this->assertEquals($before, $this->chapters());
    }

    public function test_only_a_living_book_of_the_app_is_updated_and_only_for_its_teacher(): void {
        global $USER;
        $this->publish();
        $chapters = [self::chapter('Moi', 'x')];
        $foreign = $this->getDataGenerator()->create_module('book', ['course' => $this->course->id]);
        $othercourse = $this->getDataGenerator()->create_course();
        foreach ([[$this->course->id, (int) $foreign->cmid], [$othercourse->id, $this->cmid]] as [$courseid, $cmid]) {
            try {
                update_book::execute($courseid, $cmid, $chapters, $USER->id);
                $this->fail('A Book the app did not make here was overwritten');
            } catch (\moodle_exception $e) {
                $this->assertSame('publishactivitymissing', $e->errorcode);
            }
        }
        $student = $this->getDataGenerator()->create_and_enrol($this->course, 'student');
        try {
            update_book::execute($this->course->id, $this->cmid, $chapters, $student->id);
            $this->fail('A student updated the Book');
        } catch (\required_capability_exception $e) {
            $this->assertSame(['Mot', 'Hai', 'Ba'], array_column($this->chapters(), 'title'));
        }

        \core_courseformat\formatactions::cm($this->course)->delete($this->cmid);
        $this->expectExceptionMessage(get_string('publishactivitymissing', 'local_lms_bridge'));
        update_book::execute($this->course->id, $this->cmid, $chapters, $USER->id);
    }
}
