# Visit privacy operations

Use these controls with synthetic data until the controller's decisions and the real-data acceptance in [#13](https://github.com/eXPerience83/shift-manager/issues/13) are complete. No period is set by default. Automatic expiry is disabled and no scheduler entry is installed.

## Retention and daily operation

A superadministrator with recent MFA can set or clear one period in **Organization stores → Visit retention**. The period applies to every store. Expiry starts from the definitive closing intervention's date in the store's time zone. Adding calendar months clamps to the last day of a shorter month. A visit expires at the start of the resulting local date, including visits with pending follow-up.

```sh
python -m django visit_privacy expire "$organization_id"
python -m django visit_privacy expire "$organization_id" --apply \
  --expected-months "$preview_months" --cutoff "$preview_cutoff"
```

Review the preview count, period and exact ISO timestamp before applying. Execution rechecks the period and current visit state, works in bounded store batches and may complete some batches before interruption. Retry using the reviewed cutoff or obtain a new preview. Each batch removes personal details, notes and follow-up together. Routine expiry leaves restricted and legally blocked records held.

After the controller approves the policy and the restore exercise, the operator can set `SHIFT_MANAGER_VISIT_PRIVACY_DAILY_ENABLED=1` in the scheduled command's environment exclusively. Configure one daily invocation of `python -m django visit_privacy expire-daily` through the existing host scheduler, using the application environment and the same independent journal. The command uses one cutoff and the configured period for each organization, skips organizations with no period and produces a summary without personal values. A policy change during a run stops it. Follow the failure and replay procedure below before retrying. Monitor nonzero exits and unfinished audit runs. Keep the timer and flag disabled during restore and until acceptance.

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
- **Rectification.** Supply a mode-0600 JSON file in a mode-0700 directory containing only the optional detail fields to correct. Use JSON booleans for `follow_up`, an ISO date or null for `next_contact`, and an empty string to clear a text field. The command validates all resulting detail fields, including CIF eligibility. It preserves restriction, scope and historic operational events. Audit stores the organization, operation and time without field contents.
- **Restriction and erasure.** Restricted details are hidden from ordinary lookups, follow-up and exports. The rights operator can process an approved access, change, release or erasure within the same case scope. A statutory block also closes these routine rights commands. Use `erase --dispose-block` only after the competent decision authorizes disposal. No scheduled disposal of held data is installed.

Rights mutations report whether the request was applied, already covered by a hold, made no change or found no details. An isolated restore from before visit closure preserves a replayed hold with an empty protected record. An agent can complete the restored visit without personal details while the hold is in force.

## Journal and isolated restore

Use a private persistent directory outside the database backup boundary. Keep it on protected storage with restricted access and encrypted backups independent of database backups. Set `SHIFT_MANAGER_VISIT_PRIVACY_JOURNAL` to the absolute path of the journal in both the application and the operator environment. The directory needs mode 0700 and the journal mode 0600. Keep the authoritative journal and its identity across application versions or restores.

For rectification and replay of encrypted corrections, provide `SHIFT_MANAGER_VISIT_PRIVACY_CORRECTION_KEY` to the operator process. Generate an independent Fernet key and preserve it separately from both database and journal backups. The journal binds its identity to that key on first use. Corrections persist only changed fields in authenticated ciphertext so restoring stale data reapplies the verified values. Erasure scrubs prior correction payloads for the visit from the authoritative journal and records the erasure in the same journal transaction. Treat the journal and its older copies as sensitive and include them in the controller's approved backup lifecycle. Never restore an older journal alongside its older database.

Provision a new journal once before any privacy actions, then bind the application database to revision zero while offline.

```sh
python -m django visit_privacy initialize-journal
python -m django visit_privacy replay --expected-revision 0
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

## Statistical retention assessment

Treat existing visit and intervention rows as potentially identifying after personal details are erased. Exact arrival and closure times, store, ticket number, category and intervention agent can be combined with appointments, receipts or staff knowledge. Existing per-agent and per-store reports remain scoped synthetic operational reports. Removing names and document numbers alone does not establish anonymity. [AEPD anonymous-data criteria](https://www.aepd.es/preguntas-frecuentes/0-conceptos-basicos/FAQ-0005-sobre-los-datos-anonimizados)

A candidate for longer retention is fixed, nonoverlapping organization-month totals and coarse wait distributions with no ticket, store, agent, category or exact time. Evaluate whether the population and per-customer contribution are large enough, combine or suppress sparse groups and complementary totals, and test linkage with data recipients can reasonably obtain. In a synthetic example, an organization total of 18 and an overlapping subtotal of 17 disclose the remaining store's single visit even if that store's cell is hidden. Repeated visits and rare categories can allow inference despite a large total. No numeric threshold guarantees anonymity. [AEPD anonymisation guide](https://www.aepd.es/documento/guia-basica-anonimizacion.pdf)

Before collecting real data, approve a limited operational-row lifecycle, intended recipients and filtering, residual-risk test and controls for any retained aggregate. Define a separate employee-statistics purpose and period. This change does not add a retained aggregate store or authorize publication.
