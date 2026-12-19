<?php
// Xóa đồng bộ để lần xuất bản kế tiếp không phải đợi tác vụ nền của Moodle.
define('CLI_SCRIPT', true);
require('/var/www/html/config.php');
require_once($CFG->dirroot . '/course/lib.php');

\core\session\manager::set_user(get_admin());
$course = $DB->get_record('course', ['shortname' => 'HDH-E2E'], '*', MUST_EXIST);
$cm = get_coursemodule_from_id('lti', (int)$argv[1], $course->id, false, MUST_EXIST);
course_delete_module($cm->id, false);
