<?php
namespace local_lms_bridge\task;

defined('MOODLE_INTERNAL') || die();

/** Deletes expired link requests even when no new request arrives to trigger pruning. */
final class prune_link_requests extends \core\task\scheduled_task {
    public function get_name(): string {
        return get_string('task_prunelinkrequests', 'local_lms_bridge');
    }

    public function execute(): void {
        \local_lms_bridge\link_requests::prune();
    }
}
