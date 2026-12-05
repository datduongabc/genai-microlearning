<?php
namespace local_lms_bridge;

use PHPUnit\Framework\Attributes\CoversClass;

#[CoversClass(external\create_book::class)]
#[CoversClass(external\create_quiz::class)]
#[CoversClass(service_account::class)]
final class actor_permission_test extends \advanced_testcase {
    public function test_service_admin_cannot_write_on_behalf_of_a_student(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        $user = $this->getDataGenerator()->create_user();
        $course = $this->getDataGenerator()->create_course();
        $this->expectException(\required_capability_exception::class);
        external\create_book::execute($course->id, 'Denied', [], $user->id);
    }

    public function test_real_webservice_dispatch_keeps_actor_and_activity_parameters_in_order(): void {
        global $USER;
        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $_POST['sesskey'] = sesskey();
        try {
            foreach (['book', 'quiz'] as $type) {
                $params = ['courseid' => $course->id, 'name' => 'WS ' . $type, 'actorid' => $USER->id];
                if ($type === 'book') {
                    $params['chapters'] = [['title' => 'Chapter', 'content' => '<p>Lesson</p>', 'subchapter' => 0]];
                } else {
                    $params['questions'] = [[
                        'stem' => 'Q?',
                        'choices' => ['A', 'B'],
                        'correct_index' => 0,
                        'explanation' => '',
                    ]];
                }
                $result = \core_external\external_api::call_external_function('local_lms_bridge_create_' . $type, $params);
                $this->assertFalse($result['error']);
                $this->assertGreaterThan(0, $result['data']);
            }
        } finally {
            unset($_POST['sesskey']);
        }
    }

    public function test_lms_bridge_service_is_restricted_and_requires_plugin_capability(): void {
        global $DB;
        $this->resetAfterTest();
        $service = $DB->get_record('external_services', ['shortname' => 'lms_bridge'], '*', MUST_EXIST);
        $this->assertEquals(1, (int) $service->restrictedusers);
        $this->assertSame('local/lms_bridge:use', $service->requiredcapability);
    }

    public function test_course_teacher_without_service_capability_cannot_call_write_functions(): void {
        global $DB;
        $this->resetAfterTest();
        $teacher = $this->getDataGenerator()->create_user();
        $course = $this->getDataGenerator()->create_course();
        $teacherrole = $DB->get_field('role', 'id', ['shortname' => 'editingteacher'], MUST_EXIST);
        $this->getDataGenerator()->enrol_user($teacher->id, $course->id, $teacherrole);
        $this->setUser($teacher);

        $chapters = [['title' => 'Ch 1', 'content' => '<p>Hi</p>', 'subchapter' => 0]];
        try {
            external\create_book::execute($course->id, 'Book', $chapters, $teacher->id);
            $this->fail('Teacher without local/lms_bridge:use was allowed to call create_book');
        } catch (\required_capability_exception $e) {
            $this->assertSame('nopermissions', $e->errorcode);
        }

        $questions = [['stem' => 'Q?', 'choices' => ['A', 'B'], 'correct_index' => 0, 'explanation' => '']];
        $this->expectException(\required_capability_exception::class);
        external\create_quiz::execute($course->id, 'Quiz', $questions, $teacher->id);
    }

    public function test_actor_missing_book_addinstance_is_rejected_even_when_caller_is_admin(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        $actor = $this->getDataGenerator()->create_user();
        $course = $this->getDataGenerator()->create_course();
        $context = \context_course::instance($course->id);
        $roleid = create_role('Limited author', 'limitedbookauthor', '');
        assign_capability('moodle/course:manageactivities', CAP_ALLOW, $roleid, $context->id);
        assign_capability('mod/book:addinstance', CAP_PROHIBIT, $roleid, $context->id);
        role_assign($roleid, $actor->id, $context->id);

        $this->expectException(\required_capability_exception::class);
        external\create_book::execute(
            $course->id,
            'Book',
            [['title' => 'Ch', 'content' => '<p>Body</p>', 'subchapter' => 0]],
            $actor->id
        );
    }

    public function test_actor_missing_quiz_or_question_capability_is_rejected_even_when_caller_is_admin(): void {
        $this->resetAfterTest();
        $this->setAdminUser();
        $course = $this->getDataGenerator()->create_course();
        $context = \context_course::instance($course->id);
        $questions = [['stem' => 'Q?', 'choices' => ['A', 'B'], 'correct_index' => 0, 'explanation' => '']];

        // Case 1: has manageactivities and question:add, prohibited from mod/quiz:addinstance.
        $noquiz = $this->getDataGenerator()->create_user();
        $noquizrole = create_role('No quiz', 'noquizauthor', '');
        assign_capability('moodle/course:manageactivities', CAP_ALLOW, $noquizrole, $context->id);
        assign_capability('moodle/question:add', CAP_ALLOW, $noquizrole, $context->id);
        assign_capability('mod/quiz:addinstance', CAP_PROHIBIT, $noquizrole, $context->id);
        role_assign($noquizrole, $noquiz->id, $context->id);

        try {
            external\create_quiz::execute($course->id, 'Quiz', $questions, $noquiz->id);
            $this->fail('Actor without mod/quiz:addinstance was allowed to create a quiz');
        } catch (\required_capability_exception $e) {
            $this->assertSame('nopermissions', $e->errorcode);
        }

        // Case 2: has manageactivities and mod/quiz:addinstance, prohibited from moodle/question:add.
        $noq = $this->getDataGenerator()->create_user();
        $noqrole = create_role('No question', 'noquestionauthor', '');
        assign_capability('moodle/course:manageactivities', CAP_ALLOW, $noqrole, $context->id);
        assign_capability('mod/quiz:addinstance', CAP_ALLOW, $noqrole, $context->id);
        assign_capability('moodle/question:add', CAP_PROHIBIT, $noqrole, $context->id);
        role_assign($noqrole, $noq->id, $context->id);

        $this->expectException(\required_capability_exception::class);
        external\create_quiz::execute($course->id, 'Quiz', $questions, $noq->id);
    }

    public function test_dedicated_non_admin_service_user_can_operate_bridge_for_authorized_teacher(): void {
        global $CFG, $DB;
        require_once($CFG->dirroot . '/course/externallib.php');
        require_once($CFG->dirroot . '/webservice/lib.php');
        $this->resetAfterTest();
        $teacher = $this->getDataGenerator()->create_user(['email' => 'teacher-svc@example.com']);
        $course = $this->getDataGenerator()->create_course(['visible' => 0]);
        $teacherrole = $DB->get_field('role', 'id', ['shortname' => 'editingteacher'], MUST_EXIST);
        $this->getDataGenerator()->enrol_user($teacher->id, $course->id, $teacherrole);

        $this->setAdminUser();
        set_config('enablewebservices', 1);
        $sysctx = \context_system::instance();
        $svctoken = str_repeat('a1', 16);
        $serviceuser = service_account::ensure($svctoken);
        $servicerole = $DB->get_field('role', 'id', ['shortname' => service_account::ROLE], MUST_EXIST);
        $this->setUser($serviceuser);

        $this->assertFalse(is_siteadmin($serviceuser));
        $this->assertFalse(has_capability('moodle/site:config', $sysctx, $serviceuser));

        // Link request & status.
        $req = external\request_link::execute('acct-1', $teacher->email, 'app@example.com', 'App Teacher');
        $this->assertSame('pending', $req['status']);
        $status = external\link_status::execute($req['request_id'], 'acct-1');
        $this->assertSame('pending', $status['status']);

        // Course lookup & sections (including hidden course).
        $courses = external\teacher_courses::execute($teacher->id);
        $this->assertEquals([$course->id], array_column($courses['courses'], 'id'));
        $fetched = \core_course_external::get_courses(['ids' => [$course->id]]);
        $this->assertCount(1, $fetched);
        $this->assertEquals($course->id, $fetched[0]['id']);
        $contents = \core_course_external::get_course_contents($course->id);
        $this->assertNotEmpty($contents);

        // Book & Quiz publishing.
        $bookcmid = external\create_book::execute(
            $course->id,
            'Service Book',
            [['title' => 'Ch 1', 'content' => '<p>Body</p>', 'subchapter' => 0]],
            $teacher->id
        );
        $this->assertGreaterThan(0, $bookcmid);

        $quizcmid = external\create_quiz::execute(
            $course->id,
            'Service Quiz',
            [['stem' => 'Q?', 'choices' => ['A', 'B'], 'correct_index' => 0, 'explanation' => 'Why']],
            $teacher->id
        );
        $this->assertGreaterThan(0, $quizcmid);

        $question = $DB->get_record('question', ['name' => 'Service Quiz Q1'], '*', MUST_EXIST);
        $this->assertEquals($teacher->id, (int) $question->createdby);
        $this->assertEquals($teacher->id, (int) $question->modifiedby);
        $entryid = $DB->get_field('question_versions', 'questionbankentryid', ['questionid' => $question->id], MUST_EXIST);
        $entry = $DB->get_record('question_bank_entries', ['id' => $entryid], '*', MUST_EXIST);
        $this->assertEquals($teacher->id, (int) $entry->ownerid);

        // Web service authentication enforces restrictedusers: unauthorized teacher is rejected, authorized service user succeeds.
        $service = $DB->get_record('external_services', ['shortname' => 'lms_bridge'], '*', MUST_EXIST);
        $ws = new \webservice();
        $auth = $ws->authenticate_user($svctoken);
        $this->assertEquals($serviceuser->id, (int) $auth['user']->id);

        // Unauthorized teacher cannot even generate a token because requiredcapability is enforced.
        try {
            \core_external\util::generate_token(EXTERNAL_TOKEN_PERMANENT, $service, $teacher->id, $sysctx);
            $this->fail('Unauthorized teacher was allowed to generate a token for lms_bridge');
        } catch (\moodle_exception $e) {
            $this->assertSame('nocapabilitytousethisservice', $e->errorcode);
        }

        // Even a user holding local/lms_bridge:use cannot authenticate without being listed in external_services_users.
        $unlisted = $this->getDataGenerator()->create_user(['auth' => 'webservice']);
        role_assign($servicerole, $unlisted->id, $sysctx->id);
        $unlistedtoken = \core_external\util::generate_token(EXTERNAL_TOKEN_PERMANENT, $service, $unlisted->id, $sysctx);
        $this->expectException(\webservice_access_exception::class);
        $ws->authenticate_user($unlistedtoken);
    }

    public function test_service_account_provisioning_repairs_account_and_leaves_only_the_configured_token(): void {
        global $DB;
        $this->resetAfterTest();
        $this->setAdminUser();
        set_config('enablewebservices', 1);
        $sysctx = \context_system::instance();
        $service = $DB->get_record('external_services', ['shortname' => 'lms_bridge'], '*', MUST_EXIST);
        $service->restrictedusers = 0;
        $service->requiredcapability = '';
        $DB->update_record('external_services', $service);
        $stray = $this->getDataGenerator()->create_user();
        (new \webservice())->add_ws_authorised_user((object) ['externalserviceid' => $service->id, 'userid' => $stray->id]);
        $straytoken = \core_external\util::generate_token(EXTERNAL_TOKEN_PERMANENT, $service, $stray->id, $sysctx);

        $first = service_account::ensure(str_repeat('ab', 16));
        $DB->set_field('user', 'suspended', 1, ['id' => $first->id]);
        $DB->set_field('user', 'auth', 'manual', ['id' => $first->id]);
        $token = str_repeat('cd', 16);
        $user = service_account::ensure($token);

        $this->assertEquals($first->id, $user->id);
        $user = $DB->get_record('user', ['id' => $user->id], '*', MUST_EXIST);
        $this->assertSame('webservice', $user->auth);
        $this->assertEquals(0, (int) $user->suspended);
        $this->assertFalse(is_siteadmin($user));
        $this->assertFalse(has_capability('moodle/site:config', $sysctx, $user));
        // Every capability create_book, create_quiz and the hidden-course lookups require of the caller.
        foreach (['local/lms_bridge:use', 'webservice/rest:use', 'moodle/course:viewhiddencourses',
                'mod/book:addinstance', 'mod/quiz:addinstance', 'mod/qbank:addinstance', 'moodle/question:add'] as $cap) {
            $this->assertTrue(has_capability($cap, $sysctx, $user), $cap);
        }

        $service = $DB->get_record('external_services', ['id' => $service->id], '*', MUST_EXIST);
        $this->assertEquals(1, (int) $service->restrictedusers);
        $this->assertSame('local/lms_bridge:use', $service->requiredcapability);
        $this->assertEquals([$user->id], array_values($DB->get_fieldset_select(
            'external_services_users', 'userid', 'externalserviceid = ?', [$service->id])));
        $tokens = $DB->get_records('external_tokens', ['externalserviceid' => $service->id]);
        $this->assertCount(1, $tokens);
        $this->assertSame($token, reset($tokens)->token);
        $this->assertEquals($user->id, (int) reset($tokens)->userid);
        $this->assertFalse($DB->record_exists('external_tokens', ['token' => $straytoken]));

        $this->assertEquals($user->id, (int) (new \webservice())->authenticate_user($token)['user']->id);

        $this->expectException(\invalid_parameter_exception::class);
        service_account::ensure('not-a-moodle-token');
    }
}
