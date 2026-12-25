<?php
namespace local_lms_bridge;

defined('MOODLE_INTERNAL') || die();

/**
 * The chapters of a Book this plugin made.
 *
 * Each chapter carries a mark of what the app wrote. A chapter whose mark no longer matches was changed in Moodle by
 * a teacher, and replacing the Book would throw that work away.
 */
final class book_chapters {
    /** Writes the chapters of the Book: over the ones it has, in order, so links to a chapter keep working. */
    public static function write(\stdClass $book, \context_module $context, array $chapters): void {
        global $DB;
        $existing = self::existing($book->id);
        $total = count($chapters);
        foreach (array_values($chapters) as $index => $chapter) {
            $row = (object) [
                'bookid' => $book->id,
                'pagenum' => $index + 1,
                'subchapter' => $chapter['subchapter'],
                'title' => $chapter['title'],
                'content' => clean_text($chapter['content'], FORMAT_HTML),
                'contentformat' => FORMAT_HTML,
                'hidden' => 0,
                'timemodified' => time(),
            ];
            $row->importsrc = self::mark($row, $total);
            $old = $existing[$index] ?? null;
            if ($old === null) {
                $row->timecreated = $row->timemodified;
                $row->id = $DB->insert_record('book_chapters', $row);
            } else if ($old->importsrc !== $row->importsrc) {
                $row->id = $old->id;
                $DB->update_record('book_chapters', $row);
                $stored = $DB->get_record('book_chapters', ['id' => $old->id], '*', MUST_EXIST);
                \mod_book\event\chapter_updated::create_from_chapter($book, $context, $stored)->trigger();
            }
        }
        // As mod/book/delete.php does for each chapter it removes.
        foreach (array_slice($existing, $total) as $old) {
            \core_tag_tag::remove_all_item_tags('mod_book', 'book_chapters', $old->id);
            get_file_storage()->delete_area_files($context->id, 'mod_book', 'chapter', $old->id);
            $DB->delete_records('book_chapters', ['id' => $old->id]);
            \mod_book\event\chapter_deleted::create_from_chapter($book, $context, $old)->trigger();
        }
    }

    public static function changed_in_moodle(int $bookid): bool {
        $existing = self::existing($bookid);
        foreach ($existing as $chapter) {
            if ($chapter->importsrc !== self::mark($chapter, count($existing))) {
                return true;
            }
        }
        return $existing === [];
    }

    private static function existing(int $bookid): array {
        global $DB;
        return array_values($DB->get_records('book_chapters', ['bookid' => $bookid], 'pagenum, id'));
    }

    /** The count is part of it, so a chapter deleted in Moodle shows on the ones left. */
    private static function mark(\stdClass $chapter, int $total): string {
        return 'lms_bridge:' . sha1(json_encode([
            $total, (int) $chapter->pagenum, (int) $chapter->subchapter, (int) $chapter->hidden, $chapter->title, $chapter->content,
        ]));
    }
}
