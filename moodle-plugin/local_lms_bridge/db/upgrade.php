<?php
defined('MOODLE_INTERNAL') || die();

function xmldb_local_lms_bridge_upgrade($oldversion): bool {
    global $DB, $CFG;
    if ($oldversion < 2026100801) {
        $file = new xmldb_file($CFG->dirroot . '/local/lms_bridge/db/install.xml');
        $file->loadXMLStructure();
        $table = $file->getStructure()->getTable('local_lms_bridge_requests');
        $dbman = $DB->get_manager();
        if (!$dbman->table_exists($table)) {
            $dbman->create_table($table);
        }
        upgrade_plugin_savepoint(true, 2026100801, 'local', 'lms_bridge');
    }
    if ($oldversion < 2026120500) {
        $file = new xmldb_file($CFG->dirroot . '/local/lms_bridge/db/install.xml');
        $file->loadXMLStructure();
        $table = $file->getStructure()->getTable('local_lms_bridge_exports');
        $dbman = $DB->get_manager();
        if (!$dbman->table_exists($table)) {
            $dbman->create_table($table);
        }
        upgrade_plugin_savepoint(true, 2026120500, 'local', 'lms_bridge');
    }
    if ($oldversion < 2026120501) {
        $dbman = $DB->get_manager();
        $table = new xmldb_table('local_lms_bridge_exports');
        $sectionid = new xmldb_field('sectionid', XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL, null, '0', 'courseid');
        if (!$dbman->field_exists($table, $sectionid)) {
            $dbman->add_field($table, $sectionid);
        }
        $sectionnum = new xmldb_field('sectionnum');
        if ($dbman->field_exists($table, $sectionnum)) {
            $dbman->drop_field($table, $sectionnum);
        }
        upgrade_plugin_savepoint(true, 2026120501, 'local', 'lms_bridge');
    }
    return true;
}
