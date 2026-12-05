<?php
namespace local_lms_bridge;

use PHPUnit\Framework\Attributes\CoversClass;

#[CoversClass(link_requests::class)]
#[CoversClass(external\request_link::class)]
final class link_requests_test extends \advanced_testcase {
    private function request_for($user): array {
        $this->setAdminUser();
        return link_requests::create('app-account-1', strtoupper($user->email), 'local@example.com', 'Local User');
    }

    public function test_request_remains_pending_until_its_signed_in_owner_confirms(): void {
        $this->resetAfterTest();
        $user = $this->getDataGenerator()->create_user(['email' => 'person@example.com']);
        $request = $this->request_for($user);
        $this->assertSame('pending', link_requests::status($request['request_id'], 'app-account-1')['status']);
        $this->setUser($user);
        $this->assertSame('confirmed', link_requests::confirm($request['request_id'], true));
        $this->setAdminUser();
        $status = link_requests::status($request['request_id'], 'app-account-1');
        $this->assertSame('confirmed', $status['status']);
        $this->assertEquals($user->id, $status['moodle_user_id']);
    }

    public function test_the_matched_user_gets_no_message_that_could_pass_a_stranger_as_them(): void {
        $this->resetAfterTest();
        $user = $this->getDataGenerator()->create_user(['email' => 'person@example.com']);
        $sink = $this->redirectMessages();
        $this->request_for($user);
        $this->assertSame(0, $sink->count());
    }

    public function test_another_moodle_user_cannot_confirm_the_request(): void {
        $this->resetAfterTest();
        $owner = $this->getDataGenerator()->create_user();
        $request = $this->request_for($owner);
        $this->setUser($this->getDataGenerator()->create_user());
        $this->expectException(\moodle_exception::class);
        link_requests::confirm($request['request_id'], true);
    }

    public function test_guest_session_cannot_confirm_a_request_matched_to_the_guest_account(): void {
        $this->resetAfterTest();
        $guest = guest_user();
        $request = $this->request_for($guest);
        $this->setGuestUser();
        try {
            link_requests::confirm($request['request_id'], true);
            $this->fail('A guest session confirmed a link request');
        } catch (\moodle_exception $e) {
            $this->assertSame('invalidrequest', $e->errorcode);
        }
        $this->setAdminUser();
        $this->assertSame('pending', link_requests::status($request['request_id'], 'app-account-1')['status']);
    }

    public function test_owner_can_reject_and_no_identity_is_returned(): void {
        $this->resetAfterTest();
        $user = $this->getDataGenerator()->create_user();
        $request = $this->request_for($user);
        $this->setUser($user);
        $this->assertSame('rejected', link_requests::confirm($request['request_id'], false));
        $this->setAdminUser();
        $result = link_requests::status($request['request_id'], 'app-account-1');
        $this->assertSame('rejected', $result['status']);
        $this->assertEquals(0, $result['moodle_user_id']);
    }

    public function test_expired_request_cannot_be_confirmed(): void {
        global $DB;
        $this->resetAfterTest();
        $user = $this->getDataGenerator()->create_user();
        $request = $this->request_for($user);
        $DB->set_field('local_lms_bridge_requests', 'timecreated', time() - 7200, ['requestid' => $request['request_id']]);
        $this->assertSame('expired', link_requests::status($request['request_id'], 'app-account-1')['status']);
        $this->setUser($user);
        $this->expectException(\moodle_exception::class);
        link_requests::confirm($request['request_id'], true);
    }

    public function test_request_status_is_bound_to_the_app_account(): void {
        $this->resetAfterTest();
        $request = $this->request_for($this->getDataGenerator()->create_user());
        $this->expectException(\moodle_exception::class);
        link_requests::status($request['request_id'], 'someone-else');
    }

    public function test_suspended_user_cannot_confirm_a_request(): void {
        global $DB;
        $this->resetAfterTest();
        $user = $this->getDataGenerator()->create_user();
        $request = $this->request_for($user);
        $DB->set_field('user', 'suspended', 1, ['id' => $user->id]);
        $this->assertSame('pending', link_requests::status($request['request_id'], 'app-account-1')['status']);
        $this->setUser($user);
        $this->expectException(\moodle_exception::class);
        link_requests::confirm($request['request_id'], true);
    }

    public function test_unmatched_requests_are_indistinguishable_and_expire(): void {
        global $DB;
        $this->resetAfterTest();
        $this->setAdminUser();
        $user = $this->getDataGenerator()->create_user();
        $suspended = $this->getDataGenerator()->create_user(['suspended' => 1]);
        $first = $this->getDataGenerator()->create_user();
        $second = $this->getDataGenerator()->create_user();
        $DB->set_field('user', 'email', $first->email, ['id' => $second->id]);
        $emails = [$user->email, 'unknown@example.com', $suspended->email, $first->email];
        $usercount = $DB->count_records('user');
        $ids = [];
        foreach ($emails as $email) {
            $request = link_requests::create('app', $email, 'app@example.com', 'User');
            $this->assertSame(['request_id', 'status'], array_keys($request));
            $this->assertSame('pending', $request['status']);
            $this->assertMatchesRegularExpression('/^[a-f0-9]{64}$/', $request['request_id']);
            $ids[] = $request['request_id'];
            $this->assertSame(['status' => 'pending', 'moodle_user_id' => 0],
                link_requests::status($request['request_id'], 'app'));
            $DB->set_field('local_lms_bridge_requests', 'timecreated', time() - 3600,
                ['requestid' => $request['request_id']]);
            $this->assertSame(['status' => 'expired', 'moodle_user_id' => 0],
                link_requests::status($request['request_id'], 'app'));
        }
        $this->assertCount(4, array_unique($ids));
        $this->assertEquals($usercount, $DB->count_records('user'));
    }

    public function test_unmatched_request_cannot_be_confirmed_even_by_admin(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        $request = link_requests::create('app', 'unknown@example.com', 'app@example.com', 'User');
        $this->expectException(\moodle_exception::class);
        link_requests::confirm($request['request_id'], true);
    }

    public function test_status_is_bound_to_the_integration_user_too(): void {
        $this->resetAfterTest();
        $request = $this->request_for($this->getDataGenerator()->create_user());
        $this->setUser($this->getDataGenerator()->create_user());
        $this->expectException(\moodle_exception::class);
        link_requests::status($request['request_id'], 'app-account-1');
    }

    public function test_confirm_updates_timemodified(): void {
        global $DB;
        $this->resetAfterTest();
        $user = $this->getDataGenerator()->create_user();
        $request = $this->request_for($user);
        $oldtime = time() - 600;
        $DB->set_field('local_lms_bridge_requests', 'timemodified', $oldtime, ['requestid' => $request['request_id']]);

        $this->setUser($user);
        $this->assertSame('confirmed', link_requests::confirm($request['request_id'], true));
        $updated = (int) $DB->get_field('local_lms_bridge_requests', 'timemodified', ['requestid' => $request['request_id']], MUST_EXIST);
        $this->assertGreaterThan($oldtime, $updated);
    }

    public function test_create_prunes_requests_older_than_24_hours(): void {
        global $DB;
        $this->resetAfterTest();
        $user = $this->getDataGenerator()->create_user();
        $stale = $this->request_for($user);
        $recent = $this->request_for($user);
        $DB->set_field('local_lms_bridge_requests', 'timecreated', time() - 86401, ['requestid' => $stale['request_id']]);
        $DB->set_field('local_lms_bridge_requests', 'timecreated', time() - 7200, ['requestid' => $recent['request_id']]);

        $fresh = $this->request_for($user);

        $this->assertFalse($DB->record_exists('local_lms_bridge_requests', ['requestid' => $stale['request_id']]));
        $this->assertTrue($DB->record_exists('local_lms_bridge_requests', ['requestid' => $recent['request_id']]));
        $this->assertTrue($DB->record_exists('local_lms_bridge_requests', ['requestid' => $fresh['request_id']]));
    }

    public function test_request_link_rejects_overlong_fields(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        $cases = [
            'app_account > 255' => [str_repeat('a', 256), 'user@example.com', 'app@example.com', 'App User'],
            'app_email > 254' => ['acct-1', 'user@example.com', str_repeat('a', 243) . '@example.com', 'App User'],
            'app_name > 255' => ['acct-1', 'user@example.com', 'app@example.com', str_repeat('n', 256)],
        ];
        foreach ($cases as $label => [$account, $email, $appemail, $appname]) {
            try {
                external\request_link::execute($account, $email, $appemail, $appname);
                $this->fail("Case '{$label}' was accepted");
            } catch (\invalid_parameter_exception $e) {
                $this->assertNotEmpty($e->getMessage());
            }
        }
    }
}
