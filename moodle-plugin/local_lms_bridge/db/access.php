<?php
defined('MOODLE_INTERNAL') || die();

$capabilities = [
    'local/lms_bridge:use' => [
        'riskbitmask' => RISK_SPAM | RISK_PERSONAL | RISK_XSS,
        'captype' => 'write',
        'contextlevel' => CONTEXT_SYSTEM,
        'archetypes' => [],
    ],
];
