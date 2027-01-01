# Architecture

## Pilot baseline

- Python 3.15, Django 6.1 and Gunicorn, with exact artifacts governed by `uv.lock` and the image definitions.
- PostgreSQL 19 for relational data, migrations and per-location transaction locking.
- Server-rendered HTML with local CSS and JavaScript. The service worker caches only the public assets listed in the worker.
- Docker Compose builds the application and database on the authorized host. An optional private host TLS proxy speaks to Gunicorn through a permissioned Unix socket.
- The application is a modular monolith with the accounts, queue and web shell in one runtime.

## Domain and trust boundaries

Model organizations, locations, staff membership, permissions, queue entries and service interactions. Confirm the state transitions, assignment rules and reporting requirements before freezing a schema. Define which roles can see or change each resource.

Enforce organization and location scope server-side for all reads, writes, exports and aggregate queries. Treat guessed identifiers and cross-location access as adversarial test cases. Handle concurrent assignment and queue transitions with database transactions and constraints; test on PostgreSQL.

Use secure session handling, CSRF protection, administrator MFA, auditable privileged actions, data minimization and explicit retention rules. Do not collect customer identifiers unless a validated requirement and lawful deployment policy justify them.

## Approved operational contracts

These are target requirements. Check [implementation status](HANDOFF.md) and [assignment gates](EXECUTION_PLAN.md) before relying on them.

| Decision | Owner direction, 2026-12-12 |
|---|---|
| DEC-01 | At most one active service globally per agent |
| DEC-02 | One operational agent location globally |
| DEC-03 | Single Create ticket action |
| DEC-04 | Category required on every new ticket |
| DEC-05 | Explicit choice without default |
| DEC-06 | Immediate service allowed with waiting customers |
| DEC-07 | Ordinary FIFO and manual selection retained |
| DEC-08 | Audit immediate starts with waiting customers |
| DEC-09 | Open complete form on start |
| DEC-10 | Preselect and allow correction of recorded category |
| DEC-11 | Single Finish action |
| DEC-12 | Personal details optional |
| DEC-13 | Follow-up requires valid identifier and meaningful note |
| DEC-14 | Undated pending follow-up supported |
| DEC-15 | Date required for calendar scheduling |
| DEC-16 | Retain implemented 500-character limit |
| DEC-17 | In-memory draft with stale-write protection |
| DEC-18 | Persistent drafts conditional on later privacy and security approval |
| DEC-19 | Transfer eligibility follows effective authentication policy |
| DEC-20 | Explicitly authorized own historical totals within same organization only |
| DEC-21 | Optional arrival name under P07 |
| DEC-22 | Queue, Agenda, Pending follow-ups and Reports navigation |
| DEC-23 | Search authorized note text |
| DEC-24 | Flexible DEMO 1 and DEMO 2 checkpoints |
| DEC-25 | Modular monolith with joint upgrades |
| DEC-26 | Reuse shared source archive |
| DEC-27 | Separate security, distribution and production acceptances |

```mermaid
stateDiagram-v2
    [*] --> Espera: Crear turno con categoría
    [*] --> Activa: Atención inmediata categorizada
    Espera --> Activa: FIFO o selección manual
    Espera --> Ausente: Marcar ausencia
    Ausente --> Espera: Recuperar al final de cola dentro del día local
    Ausente --> Cancelada: Fin del día local
    Espera --> Cancelada: Fin del día local
    Espera --> Cancelada: Cancelación autorizada
    Activa --> Activa: Transferencia atómica
    Activa --> Finalizada: Finalizar con motivo válido
    Finalizada --> [*]
    Cancelada --> [*]
```

| Operation within existing scope | Free agent | Busy agent |
|---|---|---|
| Create categorized waiting ticket | Yes | Yes |
| FIFO or manual claim | Waiting entry required | Deny |
| Immediate service with or without a queue | Yes | Deny |
| Receive transfer | If eligible | Deny |
| Resume, transfer out or finish own service | Inapplicable | Yes |
| Agenda, reports, absence, recovery or waiting cancellation | Existing permission | Existing permission |

Administrative grants stay independent. Store administrators retain creation only where already authorized. Coordinators retain their authorized multi-location scope. A menu, prototype or module switch never grants permission.

### Creation and service

Validate an explicit active organization category on the server. Keep an operational category available even under concurrent edits, provisioning and restore. Preserve missing historical values and labels. Separate mandatory operational capture from subsequent visibility (P03). Category selection for a new arrival must never block claims of existing entries.

In one transaction recheck scope, lock the relevant state, verify availability and category, observe waiting entries, create the immediate visit and first intervention and record provenance. Open the form after commit. Roll back all effects on failure. Preserve existing IDs, numbers, order, arrival and re-entry timestamps, categories, data, status and wait semantics. New internal numbers may follow the current allocator. No extra grant or mandatory justification.

Preserve Interaction.out_of_order. Distinguish FIFO, manual first vs later, immediate with vs without wait and transfer succession. Flag manual later and immediate with waiting as out of order. Record origin on first intervention or equivalent audit history. Preserve unknown origin for legacy data.

### Completion and drafts

Open the same form after FIFO, manual and immediate starts and on authorized resume. Show inactive historical labels and require current selection before completion. Validate every supplied phone, document and email independently. Follow-up needs a valid phone or supported document plus meaningful next action. Name recommended, company optional. A task supplies no contact authorization.

Commit permission, ownership, revision, validation, journal checks, reason, follow-up and finish together. Fail closed if required privacy verification is unavailable. Retain active service and correctable input. Protect dirty memory from polling, warn before navigation or reload where supported, guard duplicate submits and reject stale forms. Transfer invalidates the prior form. Clear sensitive state on loss of authorization, logout or expiry. Session loss never closes service. No personal drafts in URLs, local storage, IndexedDB or PWA caches.

## Authorization and privacy

Recheck each transfer under lock using the login policy, active account, usable credentials, same-store commercial grant, required factors and availability. Preserve mandatory privileged MFA on mixed accounts. Atomically end the source intervention and create its successor on the same visit. Only committed authorized data follows ownership.

Preserve active-service safeguards during reassignment. Apply the store continuity contract below to pending work. Audit old and new grants, revoke former access and invalidate stale sessions or scope. Deny former queue, agenda, details, personal data and detailed exports. Only explicitly enabled own totals within the same organization survive. Never aggregate across organizations.

Apply C01 before matching, ordering, filtering, counting, rendering and exporting. Preserve rights, restriction, erasure and retention across recovery. Keep identifiers out of logs, URLs and caches. Public displays show ticket numbers only.

## Concurrency and migration safety

Enforce both global invariants in UI, services and PostgreSQL. Serialize transitions in consistent lock order across locations, grants, agents and visits. Revalidate after locks and handle uniqueness conflicts as recoverable conflicts. Cover web, CLI, imports, invites, seed, direct writes and restores. Preflight incompatible records before constraints. Stop for authorized reconciliation on a compatible version. Never silently close, reassign, delete or fabricate history.

## First-party optional capabilities (design, not implementation)

Keep accounts, queue and web shell installed at startup in one Django runtime. Use a small static catalog of shipped capabilities, with explicit organization enablement and store restrictions only where justified. Effective access requires shipped capability, enabled scope and existing role authorization; enforce this on every direct route, mutation, export and scheduled task. Superadministrators control organization availability; store administrators may only restrict or configure explicitly delegated settings. Do not change Django app registration per tenant, query the database during application initialization, dynamically install third-party code or introduce a plugin SDK/event bus without a concrete need.

Mandatory core: queue/visits/interventions, accounts, authorization, MFA/session policies, scoped administration, audit, privacy/retention, basic reports/exports and UI/PWA. First proposed optional capability is the existing internal agenda (#111), enabled for existing deployments. Disabling must not delete schema or data, bypass privacy/retention, strand pending follow-ups or bypass required-reason completion. Block new disabled-feature writes server-side; design explicit authorized restricted resolution writes and permitted read/export paths, navigation and reminders. Test cross-tenant/store access, direct URLs, cached/offline behavior, dependencies and lifecycle. Internal follow-up is separate from external booking.

Future independently scoped capabilities: advanced reporting (#108), optional scheduled reports/SMTP (#144), professional contact and review shortcuts (#118), external calendars, store displays and self-ticketing (#112), external appointment booking (#12). External-facing capabilities default off and have separate trust boundaries. Tailscale/Tor are optional operator-managed deployment integrations under #107/#9, not web-admin controls; no automatic ingress changes. Keep one application version with Edge/Stable semantics under #142; avoid independent module release matrices and combinatorial images. This records the proposal from #111/#112, not implementation or deployment approval.

## Distribution policy

Distinguish compiled/shipped capability, distribution policy, instance/organization activation, role permission and runtime prerequisites. A deny at any layer wins; a superadministrator cannot enable an omitted or distribution-forbidden capability. For separately maintained distributions, enforce the allowlist at integration/build and runtime; do not rely on a hidden menu. Keep the public core generic, with no downstream-specific identifiers. Network integrations (Tor/Tailscale) remain operator-managed, opt-in and separate from web-admin capabilities; a distribution may exclude their code/configuration entirely. No automatic network activation.

MFA is not an optional security bypass: privileged MFA, sessions, revocation and recovery stay core. Existing authorized policy can make agent MFA optional. Review whether a user-facing configuration grouping is useful without creating a switch that disables required protections. SMTP is optional, initially off; disabling mail must preserve emergency recovery and disable dependent email verification/reset safely. Agenda is the first capability candidate; search by supported identifier, name and authorized free text (e.g. product in a note), with scoped queries, hidden-field/retention checks, bounded results and no personal search terms in logs, URL or client caches. Existing pending items must remain resolvable even when new writes are disabled.

## Report MFA and CSV

The [report policy](https://github.com/eXPerience83/shift-manager/issues/8#issuecomment-8255683612) is independent of login MFA.
Only a superadministrator may change either setting after sensitive-action
reauthentication and with an audit record. Report policy changes require a fresh
authenticator code and advance the policy revision. Preserve privileged MFA and recovery.
The three report modes are:

1. No additional report verification.
2. Require it for file generation, download and export, including CSV and direct equivalents.
3. Require it for report and history queries, search, aggregates and detail, as well as mode 2.

New production configurations default to mode 3. The migration preserves
existing behavior with mode 1. Any synthetic demonstration exception needs
isolated authorization. The default report proof lasts 15 minutes. Only the superadministrator can
configure its duration from 1 to 30 minutes. Navigation never extends it.
A trusted device or recovery code cannot satisfy this separate check.

[Report-only enrollment](https://github.com/eXPerience83/shift-manager/issues/8#issuecomment-8262849862)
preserves password-only login where all effective roles and login policy allow it.
Existing factors retain login MFA. Requiring login MFA or granting a privileged
role upgrades the requirement. Removing either condition cannot silently
downgrade it. Any return to password-only requires an explicit audited
superadministrator decision, recent strong verification, revocation of proofs,
sessions and devices, and independent review. Preserve reset and recovery safeguards.

Keep the queue, active service, agenda and authorized task resolution available.
Where a detail route is shared, return only the authorized operational fields
needed for the task. Recheck access, privacy and the required proof before
delivering results outside the generation transaction. Bind the single-use
TOTP step to the session, policy, factor generation, organization, grants
and revisions. After verification the user repeats the search or download.
See [recovery](VISIT_PRIVACY.md) for proof invalidation.

The [CSV decision](https://github.com/eXPerience83/shift-manager/issues/108#issuecomment-8255757847) keeps one human-readable format.
Use authorized UI labels in the selected language, including customer and
document types. Keep a single format without a technical export selector. Preserve structure, blanks, field policy, retention,
spreadsheet protection and revocation checks.

## Application and capability versioning

Use one runtime and lockfile. Resolve code availability, inclusion, distribution allowance, activation, permissions, dependencies, operational readiness and compatible installed revision separately. Propagate generic changes from upstream only.

Expose installed application version plus capability availability/status and compatible version/revision where meaningful, derived from packaged metadata rather than invented independent version numbers. Initially update the whole application atomically; shared schema, migrations, security policy and dependency lock make independent hot replacement unsafe by default. Future independent module updates are a feasibility question: require signed provenance, compatibility matrix, dependency and schema migration contract, data-preserving disable/rollback, atomic upgrade, audit, testing and distribution policy enforcement before introducing a module loader or separate release train. No arbitrary code upload or installation from the web UI. Review with independent architect before implementation.

## Recovery and compatibility

S01 protects the strictest applicable session limits, revocation and MFA. Verify compatible schema, keys, journal reconciliation and receipt identity before admitting restored data. Test A01 and A04 invariants after restore and rollback. See [privacy controls](VISIT_PRIVACY.md).

## Deployment acceptance

Keep the database on a private network; never expose it publicly. Persist data in controlled volumes, manage secrets outside Git, use HTTPS, document migrations and health checks, and verify backup restoration in an isolated environment.

Use synthetic data for development and test deployments. Establish capacity with representative workloads rather than claiming a fixed installation size. No production data or deployment before security, privacy, ownership and operator acceptance.

## Reason visibility and supported identification

P03 requires a service reason for completion. Subsequent reads apply the
organization's field policy and the reader's existing permissions. A hidden
reason is excluded from detail, search, filters, groupings and exports.
Authorized totals remain available without a reason breakdown.

P04 accepts Spanish DNI, NIE and company NIF/CIF, passports from any country,
foreign national identity documents and other identification documents. Check
the format and control character of newly submitted Spanish identifiers.
Validate length and content flexibly for foreign and other documents and allow
letters. Format checks do not verify authenticity. Accept international
telephone numbering. Both identifiers are optional for ordinary completion.
Follow-up needs either a valid phone or an accepted document plus a meaningful
next-action note. Validate both if supplied and retain existing records.

## Owner-approved visual direction (2026-12-13)

P01 is resolved: compact operational panel, with a collapsible desktop sidebar and fixed bottom navigation for agents on mobile (Queue, Agenda, Pending follow-ups, Reports). P02 is resolved: generic green is the default palette (`#14583E` light accent, `#A7E0B7` dark accent); retain all six palettes and default to system appearance with manual light/dark selection. See [the approved visual contract](UI_UX.md#dirección-visual-aprobada).

These decisions approve the design direction, not the sixteen detailed layouts, implementation, physical acceptance or deployment. Detailed designs and the Block B assignment plan require a separate owner approval before implementation.

## DEMO 2 product decisions · 2026-12-31

These contracts govern the upcoming slices. Implementation and acceptance
are tracked in [EXECUTION_PLAN.md](EXECUTION_PLAN.md).

### C07.2 · Store continuity

[Pending work](https://github.com/eXPerience83/shift-manager/issues/109#issuecomment-8255566898) stays in its originating store
after withdrawal or transfer. Planned moves may resolve or assign it first.
Urgent revocation cannot wait for pending tasks. Use an unassigned inbox per
store. Its authorized manager may explicitly assign one or many tasks to
eligible agents of that store. Expose only the metadata needed to assign.
Preserve the creator and intervention attribution. Audit reassignment and the
eventual resolver. Deny former-store access and prevent customer details from
following the agent or becoming visible to managers by virtue of assignment.
The active grant identifies the current holder. Recovery without a matching
proof leaves the task unassigned, including after correction and replay.
A planned move checks the current holder and all active services.

### C07.3 · Territories

[Territories](https://github.com/eXPerience83/shift-manager/issues/109#issuecomment-8256343096) are a P1 DEMO 2 target after C07.2.
Only superadministrators manage a single optional level per organization and
assign each store to zero or one territory. Coordinators may combine grants
to territories in the same organization with direct store grants. Preserve
independent grants, store administrator scope and one store per agent.
Grouping, filtering and aggregates use effective scope. Territory membership
adds no customer-detail permission. Review migrations, server authorization,
store moves and revocation independently before implementation. Keep the
hierarchy flat.

[Historical attribution](https://github.com/eXPerience83/shift-manager/issues/109#issuecomment-8262871515)
uses membership at the time of each operational fact. Keep former facts with
the former territory and later facts with the new one. Preserve unassigned and
unknown history separately. Current entitlement governs access. A move must
revoke derived access without reducing independent grants or exposing earlier
facts through the new territory. Deduplicate overlapping scopes and preserve
authorized store and organization totals. Review event boundaries and protected
recovery before enabling territory totals.

### P07 · Arrival and expiry

[Arrival name](https://github.com/eXPerience83/shift-manager/issues/117#issuecomment-8255810402) is optional. Prefill the name and
selected category or reason when service starts. Preserve mandatory category
and closure rules. Allow editing or removal of the name under field policy.
Keep one authorized record with normal privacy and retention. Cancellation erases the name. Absence permits recovery only within
the same store-local day. At the day boundary deny expired data immediately
and automatically expire unserved waiting and absent tickets, erasing names
even if cleanup runs later. Preserve only authorized non-identifying counts.
Keep active service, scheduled tasks and operation idempotency intact. Never
count expiry as a closure or restore erased names. Overnight exceptions remain
outside this scope.

### P08 · Standalone follow-ups

[New task](https://github.com/eXPerience83/shift-manager/issues/111#issuecomment-8255981441) starts from Agenda or Pending follow-ups.
Require a valid phone or supported document and a meaningful next action.
Name is optional and recommended. Date and time are optional. Dated tasks
appear in Agenda in store-local time, undated tasks in Pending. Preserve
overdue, current, upcoming, rescheduling and resolution flows. Apply the
same store continuity, rights, visibility, retention and recovery rules even
when Agenda is disabled. Only explicitly authorized actors may resolve or reassign a task. Keep task
attribution separate from tickets, visits, interventions and service statistics.

[Task retention](https://github.com/eXPerience83/shift-manager/issues/13#issuecomment-8262823895)
starts on the originating store's local creation date, including open undated
tasks. Apply the configured organization period. Edits, rescheduling,
reassignment and resolution never restart it. Warn before scheduling on or
after expiry. Deny operational access at expiry and end the task without
creating a visit. Preserve rights, holds and protected replay. An unset
period permits synthetic use only. Production defaults require separate approval.

### P09–P11 · Identity

[P09](https://github.com/eXPerience83/shift-manager/issues/110#issuecomment-8256064778) retains Shift Manager, the localized
functional descriptor, technical identifiers and URLs. Keep a generic fallback
and wrap long visible names safely. Only superadministrators
change visible identity. [P10](https://github.com/eXPerience83/shift-manager/issues/110#issuecomment-8256109250) keeps public
pages, login, favicon, manifest and installed PWA instance-wide. Authenticated
views use the authorized organization's name, logo and colors with instance
fallback. Preserve personal themes, palette preferences and contrast. Derive
organization from verified scope. Isolate caches and restores. No store overrides.

[P11](https://github.com/eXPerience83/shift-manager/issues/110#issuecomment-8256279549) admits PNG and JPEG, with WebP conditional
on safe support. Review the decoder, dependency terms, byte, dimension and
pixel limits before use. Validate actual content, reject malformed, animated
or active files including SVG, arbitrary uploads and remote URLs. Normalize,
optimize and strip metadata. Keep the
horizontal web logo and square app icon independently previewable, replaceable
and resettable. Preserve proportions and produce suitable favicon and PWA
sizes. Keep mutable branding separate from package revision. The uploader
is responsible for usage rights. The application validates file safety.

## Pending owner decisions

P01–P06 remain resolved. P07–P11 are resolved above. These gates remain open.

| ID | Decision | Before |
|---|---|---|
| P12 | Weekly summary scope | D05 |
| P13 | Stable version | E11 |
| P14 | RPO, RTO, retention and backup policy | E07 acceptance |
| P15 | Representative concurrency | E08 |
| P16 | Exact laboratory admission | Any startup |
| P17 | Rights, purpose and distribution | Real data or delivery |
