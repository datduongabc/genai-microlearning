<?php
namespace local_lms_bridge\task;

use PHPUnit\Framework\Attributes\CoversClass;

#[CoversClass(prune_link_requests::class)]
final class prune_link_requests_test extends \advanced_testcase {
    public function test_scheduled_task_deletes_only_requests_older_than_24_hours(): void {
        global $DB;
        $this->resetAfterTest();
        $this->setAdminUser();
        $user = $this->getDataGenerator()->create_user();
        $stale = \local_lms_bridge\link_requests::create('app', $user->email, 'app@example.com', 'User');
        $recent = \local_lms_bridge\link_requests::create('app', $user->email, 'app@example.com', 'User');
        $DB->set_field('local_lms_bridge_requests', 'timecreated', time() - DAYSECS - 1, ['requestid' => $stale['request_id']]);
        $DB->set_field('local_lms_bridge_requests', 'timecreated', time() - 7200, ['requestid' => $recent['request_id']]);

        $task = \core\task\manager::get_scheduled_task(prune_link_requests::class);
        $this->assertNotNull($task);
        $task->execute();

        $this->assertFalse($DB->record_exists('local_lms_bridge_requests', ['requestid' => $stale['request_id']]));
        $this->assertTrue($DB->record_exists('local_lms_bridge_requests', ['requestid' => $recent['request_id']]));
    }
}
