<?php
defined('MOODLE_INTERNAL') || die();

$tasks = [
    [
        'classname' => \local_lms_bridge\task\prune_link_requests::class,
        'blocking' => 0,
        'minute' => 'R',
        'hour' => 'R',
        'day' => '*',
        'month' => '*',
        'dayofweek' => '*',
    ],
];
