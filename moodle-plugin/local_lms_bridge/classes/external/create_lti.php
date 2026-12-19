<?php
namespace local_lms_bridge\external;

defined('MOODLE_INTERNAL') || die();

use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_value;
use local_lms_bridge\activity_requests;
use local_lms_bridge\course_access;
use mod_lti\local\types_helper;

class create_lti extends external_api {
    public static function execute_parameters(): external_function_parameters {
        return new external_function_parameters([
            'courseid' => new external_value(PARAM_INT, 'Moodle course ID'),
            'name' => new external_value(PARAM_TEXT, 'Activity name'),
            'typeid' => new external_value(PARAM_INT, 'Registered LTI tool type ID'),
            'clientid' => new external_value(PARAM_RAW, 'Registered LTI client ID'),
            'item' => new external_value(PARAM_RAW, 'Media item for the LTI launch'),
            'actorid' => new external_value(PARAM_INT, 'Linked Moodle user whose capability authorizes this write'),
            'sectionid' => new external_value(PARAM_INT, 'Section ID, or 0 to append a section'),
            'requestid' => new external_value(PARAM_ALPHANUMEXT, 'Stable key for retries'),
        ]);
    }

    public static function execute_returns(): external_value {
        return new external_value(PARAM_INT, 'Course module ID of the LTI activity');
    }

    public static function execute(int $courseid, string $name, int $typeid, string $clientid, string $item,
            int $actorid, int $sectionid, string $requestid): int {
        global $CFG, $DB;
        require_once($CFG->dirroot . '/course/modlib.php');
        require_once($CFG->dirroot . '/mod/lti/locallib.php');

        $params = self::validate_parameters(self::execute_parameters(),
            compact('courseid', 'name', 'typeid', 'clientid', 'item', 'actorid', 'sectionid', 'requestid'));
        require_capability('local/lms_bridge:use', \context_system::instance());

        if ($params['courseid'] === SITEID || $params['sectionid'] < 0 || $params['requestid'] === '') {
            throw new \invalid_parameter_exception('Khóa học, chủ đề hoặc mã yêu cầu không hợp lệ.');
        }
        if (!preg_match('~\A(?:flashcards|videos)/[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\z~', $params['item'])) {
            throw new \invalid_parameter_exception('Mã bộ flashcard hoặc video không hợp lệ.');
        }

        $course = get_course($params['courseid']);
        $context = \context_course::instance($course->id);
        self::validate_context($context);
        course_access::require_author($params['actorid'], $context);
        require_capability('mod/lti:addinstance', $context, $params['actorid']);

        $tools = types_helper::get_lti_types_by_course($course->id, $params['actorid']);
        $tool = $tools[$params['typeid']] ?? null;
        if (!$tool || $tool->clientid !== $params['clientid'] || $tool->ltiversion !== LTI_VERSION_1P3) {
            throw new \moodle_exception('ltitoolunavailable', 'local_lms_bridge');
        }
        // A tool that forces grades overrides the activity settings in lti_add_instance().
        $config = lti_get_type_config($tool->id);
        if (($config['acceptgrades'] ?? null) == LTI_SETTING_ALWAYS) {
            throw new \moodle_exception('ltitoolrequiresgrades', 'local_lms_bridge');
        }

        $params['sectionnum'] = 0;
        $moduleid = $DB->get_field('modules', 'id', ['name' => 'lti'], MUST_EXIST);
        return activity_requests::create('lti', $params, static function (int $sectionnum) use ($course, $moduleid, $params): int {
            // The registered tool owns the launch URL and container; only the item varies per activity.
            $data = (object) [
                'course' => $course->id,
                'module' => $moduleid,
                'modulename' => 'lti',
                'section' => $sectionnum,
                'visible' => 1,
                'name' => $params['name'],
                'intro' => '',
                'introformat' => FORMAT_HTML,
                'typeid' => $params['typeid'],
                'toolurl' => '',
                'securetoolurl' => '',
                'launchcontainer' => LTI_LAUNCH_CONTAINER_DEFAULT,
                // This may be a student's first launch, which names their account in the app.
                'instructorchoicesendname' => LTI_SETTING_ALWAYS,
                'instructorchoicesendemailaddr' => LTI_SETTING_ALWAYS,
                'instructorchoiceacceptgrades' => LTI_SETTING_NEVER,
                'instructorcustomparameters' => 'item=' . $params['item'],
                'grade' => 0,
                'completion' => COMPLETION_TRACKING_AUTOMATIC,
                'completionview' => COMPLETION_VIEW_REQUIRED,
                'completionexpected' => 0,
            ];
            return (int) add_moduleinfo($data, $course)->coursemodule;
        });
    }
}
