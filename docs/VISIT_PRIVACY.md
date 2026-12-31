# Visit privacy operations

Use these controls with synthetic data until the controller's decisions and the real-data acceptance in [#13](https://github.com/eXPerience83/shift-manager/issues/13) are complete. No period is set by default. Automatic expiry is disabled and no scheduler entry is installed.

New visit identifiers are optional except that follow-up needs a valid phone
or a supported document and a next-action note. Select the document type to
apply the appropriate syntax checks. No external identity service is queried.
The international document schema widens the type field and leaves historical
rows as stored. Downgrade refuses to narrow the field while new document types
exist. Restore a compatible snapshot if rollback is required, following the
privacy replay and recovery procedures below.

Spanish checks follow the [Ministry of the Interior DNI/NIE reference](https://www.interior.gob.es/opencms/es/servicios-al-ciudadano/tramites-y-gestiones/dni/calculo-del-digito-de-control-del-nif-nie) and the [Eustat entity NIF control-character table](https://www.eustat.eus/documentos/datos/CT_fusion_cas.pdf#page=24). These checks establish format and checksum only.

## Retention and daily operation

A superadministrator with recent MFA can set or clear one period in **Organization stores → Visit retention**. The period applies to every store. Expiry starts from the definitive closing intervention's date in the store's time zone. Adding calendar months clamps to the last day of a shorter month. A visit expires at the start of the resulting local date, including visits with pending follow-up.

An agent sees their own eligible pending follow-ups for the selected store. A new operational task created by an agent needs a visible syntactically usable phone or supported document (Spanish DNI/NIE, company NIF/CIF for a visible Business type, any passport, foreign national ID, or other identification document), plus a note containing the next action. Name is recommended; email alone is insufficient. This is a structural input check, not identity verification or a guarantee of actionable content. Legacy incomplete tasks stay in ordinary authorized visit history, but not pending lists, reminders or agenda counts; the authorized final agent may resolve them without rescheduling when the follow-up field is visible. If follow-up is disabled in the form, no contact date can be entered. Hidden fields cannot qualify a task. Note eligibility uses the same built-in PostgreSQL Unicode collation and alphanumeric predicate on submission and agenda queries (UTF-8 PostgreSQL 19 baseline). Approved rights rectification and authoritative journal replay may restore or correct the stored follow-up flag and date even when operational eligibility is not met. They do not create an eligible operational task by themselves: the same current visibility, identifier, note, authorization and privacy predicates apply to all pending lists, reminders, agendas and rescheduling. This distinction preserves accurate correction and recovery without inventing personal data. Rectification, restriction and erasure remain available and can make a task ineligible without deleting the visit. Date shortcuts and the Monday–Sunday agenda use the store's local date. An undated follow-up stays in the unscheduled list. Dismissing a reminder hides it for the current store's local day and session. The underlying tasks stay pending until resolved or no longer eligible. A store administrator's weekly view shows staff counts only, within the admin's explicitly authorized store. Approve the visibility of employee activity, the business purpose and permitted contact channels before collecting or using real data. A follow-up task grants no permission to contact a customer and does not change the expiry date.

```sh
python -m django visit_privacy expire "$organization_id"
python -m django visit_privacy expire "$organization_id" --apply \
  --expected-months "$preview_months" --cutoff "$preview_cutoff"
```

Review the preview count, period and exact ISO timestamp before applying. Execution rechecks the period and current visit state, works in bounded store batches and may complete some batches before interruption. Retry using the reviewed cutoff or obtain a new preview. Each batch removes personal details, notes and follow-up together. Routine expiry leaves restricted and legally blocked records held.

After the controller approves the policy and the restore exercise, the operator can set `SHIFT_MANAGER_VISIT_PRIVACY_DAILY_ENABLED=1` in the scheduled command's environment exclusively. Configure one daily invocation of `python -m django visit_privacy expire-daily` through the existing host scheduler, using the application environment and the same independent journal. The command uses one cutoff and the configured period for each organization, skips organizations with no period and produces a summary without personal values. A policy change during a run stops it. Follow the failure and replay procedure below before retrying. Monitor nonzero exits and unfinished audit runs. Keep the timer and flag disabled during restore and until acceptance.

The same daily command also records expired waiting and absent tickets in batches of up to 200 per store. This step uses the current store-local date even where no visit retention period is configured. Queue reads and transitions exclude prior-day unserved tickets immediately, including before cleanup or after restoring an older archive. The command keeps original numbers, timestamps and creation receipts. It creates no interventions and leaves active services and scheduled follow-ups intact. Verify the separate expiry count on retry. Arrival-name storage requires its own erasure and replay controls before use.

An optional name given at arrival uses the visit's single protected detail record. It is absent from the creation receipt and queue responses. Only the authorized active agent sees the prefill when the field is visible. Cancellation and expiry of unattended tickets remove this name. When the agent removes or replaces it on completion, the same journal records the removal of the earlier arrival record. Replay removes that record from older backups without inventing a closure. Verify that a restored active service opens without the erased name and that correctly retained, attended visits remain available. No name is stored in the journal entry for erasure.

## Restricted rights operations

The controller's approved private case process verifies identity proportionately, identifies affected visits, records scope, decision, timing, operator and recipient notifications, and authorizes shell access. Resolve the organization ID and internal visit ID in that process. There is no public rights endpoint. The superadministrator's web setting remains the period alone. Do not copy requests or personal values into shell arguments, audit records, CI or repository issues.

```sh
python -m django visit_privacy access "$organization_id" "$visit_id" --output "$private_copy"
python -m django visit_privacy rectify "$organization_id" "$visit_id" --input "$private_correction"
python -m django visit_privacy restrict "$organization_id" "$visit_id"
python -m django visit_privacy release "$organization_id" "$visit_id"
python -m django visit_privacy block "$organization_id" "$visit_id"
python -m django visit_privacy erase "$organization_id" "$visit_id"
```

- **Access.** The command creates a single private JSON file with mode 0600 in a private directory. It never writes the values to stdout or replaces an existing path. Review and redact personal values about third parties before transmitting a copy through an approved channel and dispose of staging copies under the approved case policy. Authorization and recipient remediation apply to previously delivered copies. An established business export and this rights operation have different authorization and delivery procedures.
- **Rectification.** Supply a mode-0600 JSON file in a mode-0700 directory containing only the optional detail fields to correct. Use JSON booleans for `follow_up`, an ISO date or null for `next_contact`, and an empty string to clear a text field. The command validates all resulting detail fields, including CIF eligibility. For `carrier`, use an empty string to clear the value, `unknown` or `other` for the explicit choices, or `name:` followed by the recorded label. The label is a snapshot of 1–120 characters without line feeds or nulls. A correction can retain a historical label even when the catalog has changed. Rectification preserves restriction, scope and historic operational events. Audit stores the organization, operation and time without field contents.
- **Restriction and erasure.** Restricted details are hidden from ordinary lookups, follow-up and exports. The rights operator can process an approved access, change, release or erasure within the same case scope. A statutory block also closes these routine rights commands. Use `erase --dispose-block` only after the competent decision authorizes disposal. No scheduled disposal of held data is installed.

Rights mutations report whether the request was applied, already covered by a hold, made no change or found no details. An isolated restore from before visit closure preserves a replayed hold with an empty protected record. An agent can complete the restored visit without personal details while the hold is in force.

## Journal and isolated restore

Use a private persistent directory outside the database backup boundary. Keep it on protected storage with restricted access and encrypted backups independent of database backups. Set `SHIFT_MANAGER_VISIT_PRIVACY_JOURNAL` to the absolute path of the journal in both the application and the operator environment. The directory needs mode 0700 and the journal mode 0600. Keep the authoritative journal and its identity across application versions or restores.

For rectification and replay of encrypted corrections, provide `SHIFT_MANAGER_VISIT_PRIVACY_CORRECTION_KEY` to the operator process. Generate an independent Fernet key and preserve it separately from both database and journal backups. The journal binds its identity to that key on first use. Corrections persist only changed fields in authenticated ciphertext so restoring stale data reapplies the verified values. Erasure scrubs prior correction payloads for the visit from the authoritative journal and records the erasure in the same journal transaction. Treat the journal and its older copies as sensitive and include them in the controller's approved backup lifecycle. Never restore an older journal alongside its older database.

Provision a new journal once for a verified new installation before any privacy actions, then bind the application database to revision zero while offline.

```sh
python -m django visit_privacy initialize-journal
python -m django visit_privacy journal-status
python -m django visit_privacy replay --expected-journal "$verified_journal" --expected-revision 0
```

Record the authoritative journal identity and latest revision independently using `python -m django visit_privacy journal-status`. If capturing a copy while writes are possible, use SQLite's consistent backup mechanism. Keep the journal through the last date a covered database can be restored. Never initialize another journal to bring an older database online.

Restore into isolation with the scheduled expiry disabled and no application traffic. Apply migrations offline, connect to the latest verified independent journal, and run

```sh
python -m django visit_privacy replay --expected-journal "$verified_journal" \
  --expected-revision "$verified_revision"
```

Run it again to verify idempotence. Readiness and personal-data routes fail closed when using a configured journal that is missing or out of sync. Verify readiness plus a corrected, restricted and removed record before switching traffic. Keep access closed if the latest journal, its expected identity or revision, the required correction key or the completeness of protected operations cannot be verified. For the container rehearsal, the restored database, journal and runtime configuration must be mounted or provisioned separately. An interrupted mutation that advanced the journal also requires isolated replay before resuming personal-data operations.

If a remaining correction targets a restored visit that is open or lacks eligible details, replay stops without advancing the checkpoint. Keep the instance isolated and choose a compatible backup with that visit's closure and detail record. The patch only contains changed fields and cannot reconstruct the original record.

Use a runtime that supports the privacy schema during recovery. The journal upgrade also replaces the old operations table and closes personal-data routes and operator writes in runtimes that predate correction replay. The migration renames the personal-details table so older runtimes cannot read it. Downgrade is refused once the journal is bound, the period is configured, or privacy evidence exists. A pre-privacy backup requires migration and replay in isolation before serving traffic.

## Protected startup and access recovery

The protected profile is the default. Use `compose.protected.yaml` with the base Compose file and set the private journal directory, configured identity, independently verified minimum revision, a fresh recovery ID and the separately held MFA key. Use owner-only permissions for this directory and the mode-0600 journal. The DB checkpoint must match the head of the authoritative journal. Rights actions can advance that head after cutover, so the independently confirmed revision remains the minimum until the next recovery. Keep the active journal on storage independent of the database archive. Keep automatic expiry disabled.

1. **Freeze the source.** Keep client ingress closed and stop the app, scheduled jobs and operator writes on the verified current source. Use its last authoritative database and current journal. A later independently verified security state may act as source if it includes every intervening change. If post-backup state cannot be verified, keep access closed until the operator reconstructs and approves current state independently. Files taken only from the restored archive cannot establish current authorization.
2. **Capture a reference.** In an offline operator process using the current source, set the verified journal identity and minimum revision. Generate a fresh target ID with `openssl rand -hex 16`. Capture to a new file within a separate mode-0700 directory. Keep the SHA-256 in the private recovery record independently from the reference file. Verify current source and journal again before approving the switch if any writes resumed. Treat the reference as confidential staff and policy data and stage it privately. Use a separate bind for this one-shot operator exchange if running in a container. Encrypt retained copies under the approved recovery lifecycle. No passwords, usable password hashes, seeds, login codes or visit contents are exported by this command.
3. **Restore and replay in isolation.** Follow the [encrypted restore procedure](TEST_DEPLOYMENT.md#recovery-rehearsal) with a new database project and volume, with no proxy or app listener. Use a custom-format logical archive with `pg_restore` into the separately created database without `--create`. That option would restore database comments and settings. Run migrations if required. Under the protected profile set the new `SHIFT_MANAGER_RECOVERY_ID`, and independently confirm and set `SHIFT_MANAGER_VISIT_PRIVACY_JOURNAL_ID` and `SHIFT_MANAGER_VISIT_PRIVACY_MIN_REVISION` for this cutover. Use the confirmed exact current revision for replay. Pass the correction key only to the operator process when needed.
4. **Reconcile and verify.** Apply the reference by its trusted digest and rerun the same commands to verify safe retry. Reconciliation deletes restored sessions, applies verified roles and export vetoes, and reuses a password or factor only when it matches the reference. Recovery codes survive only if they were unused in both sources. A changed or unverifiable password requires an approved private reset. A changed or unverifiable factor requires verified re-enrollment with the existing `enroll_factor` command. Reconciliation restores mandatory MFA for every organization, invalidates trusted devices and preserves the strictest inactivity and absolute session limits from the archive, verified current reference and application defaults. A fresh cutover requires a version 2 reference containing valid current organization session limits; a version 1 reference cannot establish these limits. Capture from the verified current source using the updated application before attempting a new cutover. If that source is unavailable, keep admission closed and arrange separately reviewed recovery; do not fabricate policy values. A matching already reconciled receipt retains its existing digest-checked retry behavior. The version 1 retry requires the original reference, its verified digest and a matching cutover marker on the same database. If reconciliation fails on an incompatible schema, keep the target isolated. A failed reconciliation rolls back its database writes. Previously committed migration or journal-replay steps remain in the target. Use a fresh isolated restore for a retry that requires changing the schema or runtime. Before approving cutover, use the verified staff and grants reference to identify active commercial staff without a usable enrolled factor, including those who previously signed in with only a password. Verify their identity and enroll a factor privately with `enroll_factor` before restoring their access. Keep accounts without a verified factor unable to sign in. Accounts absent from the trusted reference are disabled. Reprovision authorized staff added after the archive through the existing private account and role procedures. Keep unmatched historical export vetoes until an authorized operator can verify their disposition. If a current veto cannot be represented with its verified audit actor in the target, reconciliation refuses admission.
5. **Approve cutover.** Before allowing ingress, verify 503 without the expected journal or before reconciliation, 200 readiness with the current pair, denied sessions and grants, legitimate login, the current field and export policies, and the replayed rights on sample fictional records. Review any restore-induced queue gaps or obsolete active interventions offline. Record the archive and reference digests, journal identity and revision, recovery ID and reconciliation counts in the private record. Keep the source frozen and preserve its volume. Use a fresh project and recovery ID for any subsequent restore after a cutover.

```sh
# On the offline current source, after journal binding.
python -m django recover_access capture --recovery-id "$recovery_id" --output "$private_reference"
# On the isolated PostgreSQL target, after configuring the protected profile.
python -m django visit_privacy replay --expected-journal "$verified_journal" \
  --expected-revision "$verified_revision"
python -m django recover_access apply --isolated --input "$private_reference" \
  --expected-sha256 "$verified_reference_sha256"
```

For initial setup, use the verified empty database itself as the offline source. In Compose, run `initialize-journal` and `journal-status` as one-shot commands with the base file, the private directory bind-mounted, and `SHIFT_MANAGER_VISIT_PRIVACY_JOURNAL` set to the mounted file path. Set the reported identity and revision in the protected overlay, then replay revision zero. Capture with `--initialize` and apply against the empty database before provisioning users and organizations. Capturing a normal reference requires an admitted source. The reconciliation transaction writes an admission receipt and stores the matching recovery ID as the first line of the PostgreSQL database comment, preserving any existing notes. Leave that line under control of the recovery command. An imported receipt alone cannot open a newly restored database. The default profile serves only liveness until the protected checks pass. Use the explicitly selected synthetic profile only for disposable tests authorized to omit this recovery boundary. That profile refuses staff and operational routes if the database has a protected recovery receipt.

## Statistical retention assessment

Treat existing visit and intervention rows as potentially identifying after personal details are erased. Exact arrival and closure times, store, ticket number, category and intervention agent can be combined with appointments, receipts or staff knowledge. Existing per-agent and per-store reports remain scoped synthetic operational reports. Removing names and document numbers alone does not establish anonymity. [AEPD anonymous-data criteria](https://www.aepd.es/preguntas-frecuentes/0-conceptos-basicos/FAQ-0005-sobre-los-datos-anonimizados)

A candidate for longer retention is fixed, nonoverlapping organization-month totals and coarse wait distributions with no ticket, store, agent, category or exact time. Evaluate whether the population and per-customer contribution are large enough, combine or suppress sparse groups and complementary totals, and test linkage with data recipients can reasonably obtain. In a synthetic example, an organization total of 18 and an overlapping subtotal of 17 disclose the remaining store's single visit even if that store's cell is hidden. Repeated visits and rare categories can allow inference despite a large total. No numeric threshold guarantees anonymity. [AEPD anonymisation guide](https://www.aepd.es/documento/guia-basica-anonimizacion.pdf)

Before collecting real data, approve a limited operational-row lifecycle, intended recipients and filtering, residual-risk test and controls for any retained aggregate. Define a separate employee-statistics purpose and period. This change does not add a retained aggregate store or authorize publication.
