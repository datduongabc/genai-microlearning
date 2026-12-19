<?php
namespace local_lms_bridge\external;

use PHPUnit\Framework\Attributes\CoversClass;

#[CoversClass(create_lti::class)]
final class create_lti_test extends \advanced_testcase {
    private const ITEM = 'flashcards/01234567-89ab-cdef-0123-456789abcdef';
    private const CLIENT_ID = 'media-client';
    private const URL = 'https://tool.example.edu/api/lti/launch';

    private \stdClass $course;
    private int $typeid;
    private int $actorid;

    protected function setUp(): void {
        global $CFG, $USER;
        parent::setUp();
        require_once($CFG->dirroot . '/mod/lti/locallib.php');
        $this->resetAfterTest();
        $this->setAdminUser();
        $this->actorid = (int) $USER->id;
        $this->course = $this->getDataGenerator()->create_course(['enablecompletion' => 1]);
        $this->typeid = $this->getDataGenerator()->get_plugin_generator('mod_lti')->create_tool_types([
            'name' => 'Media tool',
            'baseurl' => self::URL,
            'clientid' => self::CLIENT_ID,
            'ltiversion' => LTI_VERSION_1P3,
            'state' => LTI_TOOL_STATE_CONFIGURED,
            'lti_coursevisible' => LTI_COURSEVISIBLE_ACTIVITYCHOOSER,
            'lti_acceptgrades' => LTI_SETTING_NEVER,
        ]);
    }

    private function create(int $sectionid = 0, string $clientid = self::CLIENT_ID, string $item = self::ITEM): int {
        return create_lti::execute(
            $this->course->id, 'Flashcard: Bài 1', $this->typeid, $clientid, $item, $this->actorid, $sectionid, 'media-request'
        );
    }

    public function test_created_activity_uses_the_registered_tool_and_sends_the_item_in_the_launch(): void {
        global $CFG, $DB, $PAGE;
        require_once($CFG->dirroot . '/mod/lti/upgradelib.php');
        mod_lti_verify_private_key();
        $cmid = $this->create();
        $cm = get_coursemodule_from_id('lti', $cmid, $this->course->id, false, MUST_EXIST);
        $activity = $DB->get_record('lti', ['id' => $cm->instance], '*', MUST_EXIST);
        $this->assertSame('Flashcard: Bài 1', $activity->name);
        $this->assertEquals($this->typeid, $activity->typeid);
        $this->assertSame('', $activity->toolurl);
        $this->assertEquals(LTI_LAUNCH_CONTAINER_DEFAULT, $activity->launchcontainer);
        $this->assertEquals(LTI_SETTING_NEVER, $activity->instructorchoiceacceptgrades);
        $this->assertFalse($DB->record_exists('grade_items', ['itemmodule' => 'lti', 'iteminstance' => $activity->id]));
        $this->assertEquals(COMPLETION_TRACKING_AUTOMATIC, $cm->completion);
        $this->assertEquals(COMPLETION_VIEW_REQUIRED, $cm->completionview);

        $PAGE->set_cm($cm, $this->course);
        $activity->cmid = $cmid;
        [$url, $params] = lti_get_launch_data($activity, 'launch-nonce');
        $this->assertSame(self::URL, $url);
        $payload = explode('.', $params['id_token'])[1];
        $claims = json_decode(base64_decode(strtr($payload, '-_', '+/')), true, 512, JSON_THROW_ON_ERROR);
        $this->assertSame(self::ITEM, $claims['https://purl.imsglobal.org/spec/lti/claim/custom']['item']);
    }

    public function test_replay_after_move_and_recreation_after_delete(): void {
        global $DB;
        $other = \core_courseformat\formatactions::section($this->course)->create();
        $first = $this->create();
        $this->assertSame($first, $this->create());
        $actions = \core_courseformat\formatactions::cm($this->course);
        $this->assertTrue($actions->move_end_section($first, $other->id));
        $this->assertSame($first, $this->create());
        $this->assertEquals($other->id, $DB->get_field('course_modules', 'section', ['id' => $first]));

        $actions->delete($first);
        $replacement = $this->create($other->id);
        $this->assertNotSame($first, $replacement);
        $this->assertSame($replacement, $this->create());
        $this->assertEquals($other->id, $DB->get_field('course_modules', 'section', ['id' => $replacement]));
        $this->assertEquals(1, $DB->count_records('lti', ['course' => $this->course->id]));
        $this->assertEquals(1, $DB->count_records('local_lms_bridge_exports', ['requestid' => 'media-request']));
    }

    public function test_wrong_client_id_is_refused(): void {
        $this->expectException(\moodle_exception::class);
        $this->expectExceptionMessage(get_string('ltitoolunavailable', 'local_lms_bridge'));
        $this->create(clientid: 'another-client');
    }

    public function test_tool_hidden_from_the_course_is_refused(): void {
        global $DB;
        $DB->insert_record('lti_coursevisible', (object) [
            'typeid' => $this->typeid,
            'courseid' => $this->course->id,
            'coursevisible' => LTI_COURSEVISIBLE_NO,
        ]);
        $this->expectException(\moodle_exception::class);
        $this->expectExceptionMessage(get_string('ltitoolunavailable', 'local_lms_bridge'));
        $this->create();
    }

    public function test_actor_who_can_manage_activities_but_cannot_add_lti_is_refused(): void {
        global $DB;
        $actor = $this->getDataGenerator()->create_user();
        $this->getDataGenerator()->enrol_user($actor->id, $this->course->id, 'editingteacher');
        $this->actorid = (int) $actor->id;
        $context = \context_course::instance($this->course->id);
        $roleid = $DB->get_field('role', 'id', ['shortname' => 'editingteacher'], MUST_EXIST);
        assign_capability('mod/lti:addinstance', CAP_PROHIBIT, $roleid, $context->id, true);

        $this->assertTrue(has_capability('moodle/course:manageactivities', $context, $actor->id));
        $this->expectException(\required_capability_exception::class);
        $this->create();
    }

    public function test_bad_item_is_refused(): void {
        $this->expectException(\invalid_parameter_exception::class);
        $this->create(item: self::ITEM . "\nitem=videos/01234567-89ab-cdef-0123-456789abcdef");
    }
}
