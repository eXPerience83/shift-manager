# Visit privacy operations

Use these controls with synthetic data until the controller's decisions and the real-data acceptance in [#13](https://github.com/eXPerience83/shift-manager/issues/13) are complete. There is no scheduled expiry task or default period.

## Retention and rights controls

A superadministrator with recent MFA can set or clear one period in **Organization stores → Visit retention**. The period applies to every store. Expiry starts from the definitive closing intervention's date in the store's time zone. Adding calendar months clamps to the last day of a shorter month. A visit expires at the start of the resulting local date, including visits with pending follow-up.

An authorized operator runs commands through restricted shell access. Use an organization identifier, and where required an internal visit identifier from a verified request. Record the request, identity check, authorization and outcome in the controller's restricted case record. Keep customer values out of commands, shell history, operational audit and journal. The application's audit stores organization, policy or operation, timestamps and affected counts. Use the organization's approved procedures for copies, corrections, notifications to recipients and disposal after a hold before accepting real data.

```sh
python -m django visit_privacy expire "$organization_id"
python -m django visit_privacy expire "$organization_id" --apply \
  --expected-months "$preview_months" --cutoff "$preview_cutoff"
python -m django visit_privacy restrict "$organization_id" "$visit_id"
python -m django visit_privacy block "$organization_id" "$visit_id"
python -m django visit_privacy erase "$organization_id" "$visit_id"
```

Review the preview count, period and exact ISO timestamp before applying. Execution rechecks the period and current visit state, works in bounded store batches and may complete some batches before interruption. Retry using the reviewed cutoff or obtain a new preview. Each batch removes personal details, notes and follow-up together. Restriction and legal blocking hide the personal record from consultations, searches, follow-up and exports. Held records are excluded from routine expiry and direct erasure. Restriction, blocking and erasure report whether the operation was applied, already covered by a hold, or found no details. An isolated restore from before visit closure preserves a replayed hold with an empty protected record. An agent can complete the restored visit without personal details while the hold is in force. Lifting a hold, rectification and disposal at the end of a legal hold require an approved rights process and replay handling before use with real records.

The operational ticket and its interventions remain for synthetic reporting. Precise times, small groups, categories and employee attribution can make historical records identifying. Real-data acceptance must specify the lawful retention and safeguards for those operational rows and separately validate any aggregates that will be kept as anonymous.

## Journal and isolated restore

Use a private persistent directory outside the database backup boundary. Keep it on protected storage with restricted access and encrypted backups independent of database backups. Set `SHIFT_MANAGER_VISIT_PRIVACY_JOURNAL` to the absolute path of the journal in both the application and the operator environment. The directory needs mode 0700 and the journal mode 0600. The journal stores minimally linkable references and protective actions. Limit access and retain it for at least as long as a covered database backup can be restored. Keep the current journal and preserve its identity across application versions or restores.

Provision a new journal once before any privacy actions, then bind the application database to revision zero while offline.

```sh
python -m django visit_privacy initialize-journal
python -m django visit_privacy replay --expected-revision 0
```

For maintenance, record the current revision from the authoritative journal using `python -m django visit_privacy journal-status`. If capturing a copy while writes are possible, use SQLite's consistent backup mechanism. Preserve the authoritative revision independently of the restored database. Never initialize another journal to bring an older database online.

Restore into isolation with no worker or operator application traffic. Apply migrations offline, connect to the latest verified independent journal, and run `python -m django visit_privacy replay --expected-revision "$verified_revision"`. Run it again to verify idempotence. Readiness and personal-data routes fail closed when using a configured journal that is missing or out of sync. Verify readiness, a removed record and each applicable restriction before switching traffic. Keep access closed if the latest journal, its expected revision or the completeness of protected operations cannot be verified. For the container rehearsal, the restored database, journal and runtime configuration must be mounted or provisioned separately. An interrupted mutation that advanced the journal also requires isolated replay before resuming personal-data operations.

Use a runtime that supports the privacy schema during recovery. The migration renames the personal-details table so older runtimes cannot read it. Downgrade is refused once the journal is bound, the period is configured, or privacy evidence exists. A pre-privacy backup still requires migration and replay in isolation before serving traffic.
