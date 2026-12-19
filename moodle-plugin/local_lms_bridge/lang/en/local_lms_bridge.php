<?php
defined('MOODLE_INTERNAL') || die();

$string['pluginname'] = 'LMS Bridge';
$string['lms_bridge:use'] = 'Use the LMS Bridge web service';
$string['privacy:metadata'] = 'LMS Bridge stores Moodle account confirmation requests with the requesting app account name and email.';
$string['task_prunelinkrequests'] = 'Delete link requests older than 24 hours';

$string['invaliduser'] = 'No single active Moodle account matches this email.';
$string['invalidrequest'] = 'This request is unavailable, expired, or belongs to another account.';
$string['linksubject'] = 'Confirm Microlearning account link';
$string['linkmessage'] = 'An app account named {$a->name} ({$a->email}) asks to link to your Moodle account. The app does not verify this name or email. Confirm only if you started this request yourself in the app a moment ago and opened this page from there. The request expires after one hour.';
$string['confirm'] = 'Confirm link';
$string['reject'] = 'Reject link';
$string['status_confirmed'] = 'Link confirmed. Return to the app to finish linking.';
$string['status_rejected'] = 'Link rejected.';
$string['status_expired'] = 'Request expired. Start a new request in the app.';
$string['publishactivitymissing'] = 'An activity from this publish request is missing from its original section.';
$string['ltitoolunavailable'] = 'Công cụ LTI 1.3 đã đăng ký không khả dụng trong khóa học này.';
$string['ltitoolrequiresgrades'] = 'Công cụ LTI này bắt buộc nhận điểm.';
