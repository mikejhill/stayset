# UX Contract

Every promise Stayset makes to the person using it, one per row, with the
tests that prove it. Add the row and its test in the same change as the
behavior; `tests/ux/test_ux_contract.py` fails if a named test does not exist.
Principles are in [philosophy.md](philosophy.md).

## Promises

| ID | Promise | Evidence |
| --- | --- | --- |
| UX-01 | Checking never changes the machine; it shows exactly what a repair would do. | `test_check_never_writes`, `test_check_previews_actions_without_running`, `test_check_reports_drift_without_changing` |
| UX-02 | A repair counts only when the new value reads back, and a second repair changes nothing. | `test_value_that_does_not_stick`, `test_second_run_is_compliant` |
| UX-03 | When Windows or an app puts a value back, the next check reports it and the next repair fixes it. | `test_drift_detection_after_external_change`, `test_drift_after_windows_update_is_reported_and_repaired`, `test_disable_survives_an_app_update_and_undoes` |
| UX-04 | Undo restores the exact earlier values of a run, including values Stayset does not understand. | `test_undo_restores_and_records`, `test_set_then_repair_then_undo` |
| UX-05 | Something Stayset cannot undo says so before it runs, with how to recover. | `test_check_warns_before_removal`, `test_undo_of_removal_fails_with_recovery` |
| UX-06 | One failing setting never stops the others, and every outcome is reported. | `test_plugin_exceptions_are_isolated`, `test_write_failure` |
| UX-07 | A setting that needs administrator rights says so instead of failing silently. | `test_needs_admin_before_writing`, `test_list_shows_admin_and_current_value` |
| UX-08 | In the app, an admin action as a standard user asks Windows once and runs only that action elevated. | `test_admin_repair_needs_the_helper`, `test_finish_as_administrator`, `test_admin_job_as_standard_user` |
| UX-09 | The elevated helper runs only its fixed list of operations and nothing sent to it can run other code. | `test_refuses_unknown_operations`, `test_pickles_are_not_accepted`, `test_wrong_key_is_rejected` |
| UX-10 | Every CLI command and option has a named control in the app. | `test_every_cli_path_is_mapped`, `test_every_mapped_control_exists` |
| UX-11 | A clean-up shows every item and its size before removing anything, and files go to quarantine first. | `test_plans_old_files_and_explains_skips`, `test_preview_shows_each_plan`, `test_quarantine_run_restore` |
| UX-12 | Irreversible clean-ups and every uninstall need the plan id typed back; Cancel is the default. | `test_locked_files_are_skipped_and_delete_needs_typing`, `test_typed_plan_runs_after_confirmation`, `test_confirm_defaults_to_cancel` |
| UX-13 | Clean-up never touches a protected folder or follows a link out of its roots. | `test_refuses_protected_roots_nested_in_a_job_root`, `test_allowed_paths_never_escape_or_hit_protected`, `test_dot_dot_never_escapes` |
| UX-14 | Declining a confirmation runs nothing. | `test_declined_confirmation_runs_nothing` |
| UX-15 | An unknown setting id comes with suggestions; an invalid value says why. | `test_unknown_setting_suggests`, `test_invalid_value`, `test_bad_value_shows_why` |
| UX-16 | Errors are one clear line on stderr; data goes to stdout. | `test_errors_are_one_clear_line`, `test_diagnostics_go_to_stderr_data_to_stdout` |
| UX-17 | Output works without colour or Unicode when the console cannot show them. | `test_no_color_when_piped_or_requested`, `test_ascii_fallback_on_legacy_consoles` |
| UX-18 | Every command has help with examples. | `test_top_level_help_lists_commands_and_examples`, `test_every_command_has_help` |
| UX-19 | Each setting shows where it lives and when it takes effect. | `test_show_explains_where_and_when` |
| UX-20 | The app opens on real data and says whether it is running as administrator. | `test_opens_with_every_section_and_no_errors`, `test_admin_chip_says_who_is_running` |
| UX-21 | Every app control has an accessible name, and every section has a keyboard shortcut. | `test_every_control_has_an_accessible_name`, `test_ctrl_number_switches_sections`, `test_slash_focuses_search` |
| UX-22 | The app follows the Windows light or dark theme with the brand accent. | `test_both_themes_use_the_accent` |
| UX-23 | Disabling a context-menu entry hides it with a documented switch and can be undone. | `test_verbs_use_programmatic_access_only_in_their_hive`, `test_classes_are_blocked_under_hklm`, `test_disable_and_apply_then_enable` |
| UX-24 | A backup saves what the next repair would change, and verify says whether the result is healthy. | `test_backs_up_only_drift_by_default`, `test_verify_after_preset`, `test_backup_then_apply_then_verify` |
| UX-25 | Checking 5,000 settings takes under a second. | `test_check_5000_settings` |

## Experience Rules

- **Answer first:** reports lead with the outcome (healthy, repaired,
  problems remain) and the next step; detail follows in the table.
- **Never freeze:** the app runs every service call on a worker thread;
  external commands have timeouts.
- **Safe actions:** destructive actions name their target and ask first, with
  Cancel as the default; disruptive steps (restarting Explorer) are explicit
  buttons, never implicit.
- **Every state designed:** empty tables explain what to do next; errors give
  the reason; admin-only actions as a standard user offer "Finish as
  administrator".
- **Keyboard complete:** `Ctrl+1` to `Ctrl+7` switch sections, `/` searches,
  `F5` reloads; focus order follows reading order.
- **Honest:** undocumented values, unreadable entries, and anything Stayset
  could not check are labelled as such.

## Visual Design

- **Theme:** follows the Windows light or dark mode, including live changes,
  from the palette in the [brand guide](../brand/README.md).
- **Type:** Segoe UI Variable Text 10 pt for body, 12 pt semibold for section
  headings, Segoe UI Variable Display 14 pt for the app title. No downloaded
  fonts.
- **Spacing:** multiples of 4 px; 8 px control corners, 10 px card corners,
  16 to 20 px page margins.
- **Colour:** one accent (teal) plus neutrals; status colours (ok, warn, bad)
  only mark state. Text meets WCAG AA in both themes.
- **Icons:** Windows' own (the UAC shield on admin actions); no second icon
  family.
- **Screens:** `uv run poe screenshots` captures every section in both themes
  into `docs/screenshots/` for visual review.
