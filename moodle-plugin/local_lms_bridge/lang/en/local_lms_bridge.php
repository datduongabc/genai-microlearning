<?php
defined('MOODLE_INTERNAL') || die();

$string['pluginname'] = 'LMS Bridge';
$string['lms_bridge:use'] = 'Use the LMS Bridge web service';
$string['privacy:metadata:requests'] = 'Requests from the Microlearning app to link one of its accounts to a Moodle user. They are deleted after 24 hours.';
$string['privacy:metadata:requests:userid'] = 'The Moodle user the request asks';
$string['privacy:metadata:requests:integrationuserid'] = 'The service account of the app that made the request';
$string['privacy:metadata:requests:appaccount'] = 'The ID of the app account that asks for the link';
$string['privacy:metadata:requests:appemail'] = 'The email of the app account';
$string['privacy:metadata:requests:appname'] = 'The name of the app account';
$string['privacy:metadata:requests:status'] = 'Whether the user confirmed or rejected the request, or let it expire';
$string['privacy:metadata:requests:timecreated'] = 'When the request was made';
$string['privacy:metadata:requests:timemodified'] = 'When its status last changed';
$string['privacy:metadata:microlearning'] = 'The Microlearning app reads this about users who linked their account to it, to publish into their courses and to show quiz results. What it keeps is deleted in the app, not in Moodle.';
$string['privacy:metadata:microlearning:userid'] = 'The Moodle user ID';
$string['privacy:metadata:microlearning:email'] = 'The email of a linked teacher';
$string['privacy:metadata:microlearning:courses'] = 'The courses a linked teacher can manage';
$string['privacy:metadata:microlearning:attempts'] = 'Finished attempts at quizzes published by the app: when, which answers and whether they were right';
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
$string['bookchanged'] = 'This Book was changed in Moodle after the app last wrote it.';
$string['ltitoolunavailable'] = 'Công cụ LTI 1.3 đã đăng ký không khả dụng trong khóa học này.';
$string['ltitoolrequiresgrades'] = 'Công cụ LTI này bắt buộc nhận điểm.';
