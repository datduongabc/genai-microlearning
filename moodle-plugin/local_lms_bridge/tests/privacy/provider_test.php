<?php
namespace local_lms_bridge\privacy;

use core_privacy\local\metadata\collection;
use core_privacy\local\request\approved_contextlist;
use core_privacy\local\request\approved_userlist;
use core_privacy\local\request\userlist;
use core_privacy\local\request\writer;
use local_lms_bridge\link_requests;
use PHPUnit\Framework\Attributes\CoversClass;

#[CoversClass(provider::class)]
final class provider_test extends \core_privacy\tests\provider_testcase {
    /** Two users, each with one link request, and their contexts. */
    private function two_users(): array {
        $this->resetAfterTest();
        $this->setAdminUser();
        $users = [];
        foreach (['lan', 'minh'] as $name) {
            $user = $this->getDataGenerator()->create_user();
            link_requests::create("app-$name", $user->email, "$name@app.example", ucfirst($name));
            $users[] = [$user, \context_user::instance($user->id)];
        }
        return $users;
    }

    public function test_every_stored_field_and_what_is_sent_to_the_app_are_declared(): void {
        global $DB;
        $items = provider::get_metadata(new collection('local_lms_bridge'))->get_collection();
        $this->assertCount(2, $items);
        $stored = array_keys($DB->get_columns('local_lms_bridge_requests'));
        $this->assertEqualsCanonicalizing(array_diff($stored, ['id', 'requestid']), array_keys($items[0]->get_privacy_fields()));
        foreach ($items as $item) {
            foreach ([$item->get_summary(), ...array_values($item->get_privacy_fields())] as $string) {
                $this->assertTrue(get_string_manager()->string_exists($string, 'local_lms_bridge'), $string);
            }
        }
    }

    public function test_a_user_finds_and_exports_only_their_own_requests(): void {
        [[$user, $context], [, $othercontext]] = $this->two_users();

        $this->assertEquals([$context->id], provider::get_contexts_for_userid($user->id)->get_contextids());
        $userlist = new userlist($context, 'local_lms_bridge');
        provider::get_users_in_context($userlist);
        $this->assertEquals([$user->id], $userlist->get_userids());

        // Another person's context approved by mistake still gives nothing of theirs.
        provider::export_user_data(new approved_contextlist($user, 'local_lms_bridge', [$context->id, $othercontext->id]));
        $data = writer::with_context($context)->get_data([get_string('pluginname', 'local_lms_bridge')]);
        $this->assertCount(1, $data->requests);
        $this->assertSame(['app-lan', 'lan@app.example', 'Lan', 'pending'], [
            $data->requests[0]->appaccount, $data->requests[0]->appemail, $data->requests[0]->appname, $data->requests[0]->status,
        ]);
        $this->assertFalse(writer::with_context($othercontext)->has_any_data());
    }

    public function test_deleting_one_users_data_keeps_the_others(): void {
        global $DB;
        [[$user, $context], [$other, $othercontext]] = $this->two_users();
        $left = fn() => array_map('intval', $DB->get_fieldset_select('local_lms_bridge_requests', 'userid', '', []));

        provider::delete_data_for_user(new approved_contextlist($user, 'local_lms_bridge', [$context->id, $othercontext->id]));
        $this->assertSame([(int) $other->id], $left());

        provider::delete_data_for_users(new approved_userlist($othercontext, 'local_lms_bridge', [$user->id]));
        $this->assertSame([(int) $other->id], $left());
        provider::delete_data_for_users(new approved_userlist($othercontext, 'local_lms_bridge', [$other->id]));
        $this->assertSame([], $left());
    }

    public function test_deleting_a_context_clears_its_user_only(): void {
        global $DB;
        [[, $context], [$other]] = $this->two_users();

        provider::delete_data_for_all_users_in_context(\context_system::instance());
        $this->assertEquals(2, $DB->count_records('local_lms_bridge_requests'));
        provider::delete_data_for_all_users_in_context($context);
        $this->assertEquals([$other->id], $DB->get_fieldset_select('local_lms_bridge_requests', 'userid', '', []));
    }
}
