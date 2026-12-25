<?php
namespace local_lms_bridge\privacy;

defined('MOODLE_INTERNAL') || die();

use core_privacy\local\metadata\collection;
use core_privacy\local\request\approved_contextlist;
use core_privacy\local\request\approved_userlist;
use core_privacy\local\request\contextlist;
use core_privacy\local\request\transform;
use core_privacy\local\request\userlist;
use core_privacy\local\request\writer;

/**
 * What the plugin keeps about a Moodle user, and what it hands to the Microlearning app.
 *
 * A link request belongs to the user it asks: it lives in that user's own context. The service account named in
 * integrationuserid is the app itself, not a person, so its ID is declared but gives it no data to export.
 */
final class provider implements
    \core_privacy\local\metadata\provider,
    \core_privacy\local\request\core_userlist_provider,
    \core_privacy\local\request\plugin\provider {

    private const TABLE = 'local_lms_bridge_requests';

    public static function get_metadata(collection $collection): collection {
        $fields = ['userid', 'integrationuserid', 'appaccount', 'appemail', 'appname', 'status', 'timecreated', 'timemodified'];
        $collection->add_database_table(
            self::TABLE,
            array_combine($fields, array_map(fn($field) => "privacy:metadata:requests:$field", $fields)),
            'privacy:metadata:requests'
        );
        $sent = ['userid', 'email', 'courses', 'attempts'];
        $collection->add_external_location_link(
            'microlearning',
            array_combine($sent, array_map(fn($field) => "privacy:metadata:microlearning:$field", $sent)),
            'privacy:metadata:microlearning'
        );
        return $collection;
    }

    public static function get_contexts_for_userid(int $userid): contextlist {
        $contextlist = new contextlist();
        $contextlist->add_from_sql(
            'SELECT c.id FROM {context} c JOIN {' . self::TABLE . '} r ON r.userid = c.instanceid
              WHERE c.contextlevel = :level AND r.userid = :userid',
            ['level' => CONTEXT_USER, 'userid' => $userid]
        );
        return $contextlist;
    }

    public static function get_users_in_context(userlist $userlist): void {
        $context = $userlist->get_context();
        if ($context instanceof \context_user) {
            $userlist->add_from_sql(
                'userid', 'SELECT userid FROM {' . self::TABLE . '} WHERE userid = :userid', ['userid' => $context->instanceid]
            );
        }
    }

    public static function export_user_data(approved_contextlist $contextlist): void {
        global $DB;
        foreach (self::own_contexts($contextlist) as $context) {
            $requests = [];
            foreach ($DB->get_records(self::TABLE, ['userid' => $context->instanceid], 'timecreated, id') as $request) {
                $requests[] = (object) [
                    'appaccount' => $request->appaccount,
                    'appemail' => $request->appemail,
                    'appname' => $request->appname,
                    'status' => $request->status,
                    'timecreated' => transform::datetime($request->timecreated),
                    'timemodified' => transform::datetime($request->timemodified),
                ];
            }
            if ($requests) {
                writer::with_context($context)->export_data(
                    [get_string('pluginname', 'local_lms_bridge')], (object) ['requests' => $requests]
                );
            }
        }
    }

    public static function delete_data_for_all_users_in_context(\context $context): void {
        if ($context instanceof \context_user) {
            self::delete($context->instanceid);
        }
    }

    public static function delete_data_for_user(approved_contextlist $contextlist): void {
        foreach (self::own_contexts($contextlist) as $context) {
            self::delete($context->instanceid);
        }
    }

    public static function delete_data_for_users(approved_userlist $userlist): void {
        $context = $userlist->get_context();
        if ($context instanceof \context_user && in_array($context->instanceid, $userlist->get_userids())) {
            self::delete($context->instanceid);
        }
    }

    /** The user's own context, out of those approved for them. */
    private static function own_contexts(approved_contextlist $contextlist): array {
        $userid = $contextlist->get_user()->id;
        return array_filter(
            $contextlist->get_contexts(),
            fn($context) => $context instanceof \context_user && $context->instanceid == $userid
        );
    }

    private static function delete(int $userid): void {
        global $DB;
        $DB->delete_records(self::TABLE, ['userid' => $userid]);
    }
}
