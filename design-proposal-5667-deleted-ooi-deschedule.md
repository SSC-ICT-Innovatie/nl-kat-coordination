# Design proposal: Catch boefje runner errors on deleted OOI's and deschedule

**Issue:** [SSC-ICT-Innovatie/nl-kat-coordination#5667](https://github.com/SSC-ICT-Innovatie/nl-kat-coordination/issues/5667)
**Status:** Decisions taken by @underdarknl on 2026-12-07 ([comment](https://github.com/SSC-ICT-Innovatie/nl-kat-coordination/issues/5667#issuecomment-7481534928)) — see §5 for the decision log. Implementation split into this PR and follow-ups (§5.1, §9.2).
**Author:** Drafted by an AI coding agent (GLM, via OpenCode) on behalf of the submitter
**Date:** 2026-12-07

---

## 1. Problem statement

When an OOI is deleted between the moment a boefje job is scheduled and the
moment the boefje runner pops that job, the runner cannot hydrate the input
OOI. The current behaviour is:

1. `_hydrate_boefje_meta` catches `ObjectNotFoundException` and logs
   `[info] Can't run boefje because OOI does not exist anymore`
   (`boefjes/boefjes/clients/scheduler_client.py:111-141`).
2. `pop_items` patches the task to `FAILED` and skips it
   (`boefjes/boefjes/clients/scheduler_client.py:78-85`).
3. The boefje never runs and nothing is written to Bytes.
4. The Rocky task list renders the task as
   _"Task `<id>` yielded no raw files."_
   (`rocky/assets/js/taskDetails.js:260-266`).

The race window exists because `BoefjeScheduler.process_mutations` cancels
pending _tasks_ for a deleted OOI
(`mula/scheduler/schedulers/schedulers/boefje.py:127-140`) but leaves its
_schedules_ enabled until the next `process_rescheduling` cycle (60 s
interval, `boefje.py:373-382`). Any task dispatched in that window hits the
error above.

**Impact on operations:** benign, expected races are presented as failed
tasks with no explanation. Ops users use the task list for "fleet
maintenance" — spotting boefjes that genuinely error — and this noise
undermines that.

## 2. Goals and non-goals

### Goals

- G1: Missing-OOI jobs do not appear as errors in the task list.
- G2: The schedule responsible for such a job is descheduled (idempotently —
  allow for already-deleted/disabled schedules).
- G3: Boefjes that fail for _real_ reasons keep the `FAILED` error state.
- G4: Reduce the race window itself: on OOI deletion, also remove pending
  jobs and disable schedules.

### Non-goals

- Handling the secondary race where the OOI is deleted _after_ hydration but
  _before_ the boefje writes output (issue §"Detailed description" mentions
  this surfaces as a different error — writing output associated with a
  non-existent input object). Bytes does not validate against Octopoes, so
  the write succeeds today; the failure would only surface later in a
  normalizer. Proposed as a follow-up issue.
- Changing the `openkat/deschedule` mimetype protocol itself.

## 3. Current behaviour inventory (relevant code paths)

| Path                               | File                                                  | Behaviour today                                                           |
| ---------------------------------- | ----------------------------------------------------- | ------------------------------------------------------------------------- |
| OOI deleted → cancel pending tasks | `mula/.../boefje.py:127-140`                          | Cancels tasks; **schedules untouched**                                    |
| Rescheduling notices OOI gone      | `mula/.../boefje.py:369-382`                          | Disables schedule (60 s lag)                                              |
| Runner pops task, hydrates OOI     | `boefjes/boefjes/clients/scheduler_client.py:111-141` | Raises `ObjectNotFoundException`                                          |
| Runner handles hydration failure   | `boefjes/boefjes/clients/scheduler_client.py:78-85`   | Patches task `FAILED`, skips silently                                     |
| Deschedule mimetype handling       | `mula/.../normalizer.py:87-100`                       | Deletes schedule by task hash; **does not cancel remaining queued tasks** |
| Boefje-side deschedule emission    | e.g. `boefjes/.../kat_dns_version/main.py:15`         | Returns `({"openkat/deschedule"}, reason)`                                |
| Bytes raw-file event               | `bytes/bytes/api/router.py:194-208`                   | Publishes `RawFileReceived` → triggers normalizer scheduler               |

Note: `pop_items` catches `(ValidationError, ObjectNotFoundException)`
together and maps both to `FAILED`. These are _different_ failures — plugin
gone vs. OOI gone — and proposal section 4.2 splits them.

## 4. Proposed changes

Four changes, one per component. Each is independently useful; 4.1 and 4.2
together fix the user-visible symptom, 4.3 and 4.4 shrink the race window.

### 4.1 mula — on OOI deletion, disable schedules (spec: "remove pending jobs, and schedules")

In `BoefjeScheduler.process_mutations`, DELETE branch
(`boefje.py:127-140`), in addition to `cancel_tasks`:

- Look up schedules for this scheduler whose `data` matches the deleted
  OOI's `primary_key` (`ScheduleDB` stores the `BoefjeTask` dump as JSON,
  so the existing `filters.Filter(column="data", field="input_ooi",
operator="eq", …)` pattern should apply).
- **Disable** (rather than delete) those schedules, consistent with how
  `process_rescheduling` treats vanished OOIs. Disabling keeps an audit
  trail and is reversible; deletion is reserved for explicit boefje-driven
  deschedule signals.

_Tolerate absence:_ if no schedules match, this is a no-op.

### 4.2 boefjes — surface the hydration failure as a deschedule output instead of an error

In `SchedulerAPIClient.pop_items`, split the exception handling:

- **`ObjectNotFoundException` (OOI gone — the expected race):**

  1. Save a `BoefjeMeta` to Bytes with `ended_at` set (required: Bytes
     `save_raw` resolves the meta via `get_boefje_meta_by_id`,
     `bytes/bytes/api/router.py:195`).
  2. Save a raw file with mime type `openkat/deschedule` **only** (per
     decision §5.9.1 — this is not an error/crash) and a human-readable
     proof string, e.g. `"Input OOI <reference> was deleted; job
descheduled."`
  3. Patch the task to **`COMPLETED`** as the interim status — with the
     deschedule raw attached, the task shows as successful output in the
     task view instead of an unexplained failure. The dedicated status
     (decision §5.1) will replace this in the follow-up PR.
  4. Best-effort deschedule via a **new, dedicated mula API endpoint**
     (decision §5.9.3), using `task.schedule_id` or the task hash,
     tolerating an already-deleted schedule (G2). This is belt-and-braces
     alongside 4.3; see decision §5.2.
  5. Skip the task (don't hand it to the runner).

  This mirrors an existing worker behaviour the maintainer pointed out in
  §5.4: on `ContainerError`, `DockerBoefjeHandler.handle` already has the
  worker (not the boefje) save meta + content to Bytes
  (`boefjes/boefjes/job_handler.py:94-109`). The new path follows the same
  pattern: worker-produced output on a failure the boefje itself could not
  report.

- **`ValidationError` (plugin gone — a genuine error):** keep today's
  behaviour, patch `FAILED`.

The deschedule raw flows through the existing pipeline: Bytes publishes
`RawFileReceived` → `NormalizerScheduler.process_raw_data` sees the
`openkat/deschedule` mime type → schedule deleted. Note this branch is
checked _before_ the error-mime-type skip (`normalizer.py:87` vs `:105`),
so a deschedule-only raw takes that path directly.

### 4.3 mula — deschedule branch also cancels queued tasks

In `NormalizerScheduler.process_raw_data`, the deschedule branch
(`normalizer.py:87-100`) currently only deletes the schedule. Extend it to
also cancel tasks with the same task hash that are still queued
(`QUEUED`/`PENDING`), so stale tasks don't pop later and fail. Tolerates a
missing schedule (the `if schedule:` guard already does).

### 4.4 rocky — no change required (verify)

Once 4.2 lands, a missing-OOI task carries a raw file containing the
explanation, so it renders as output in the task detail view rather than
"yielded no raw files". The frontend work (recognising the new task status,
filtering these races) is deferred to the follow-up PRs from §5.1 and §9.2.
No frontend change in this PR; to be verified during implementation.

## 5. Decisions taken (maintainer, 2026-12-07)

Log of the decision points from the original draft and how they were
resolved — kept as the record of _why_ the design is what it is.

| #   | Decision point                                                | Resolution                                                                                                                                                                                                                                                                                                                                   |
| --- | ------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 5.1 | `COMPLETED` vs. dedicated status for missing-OOI tasks        | **Dedicated status**, agreed — it mirrors how timeouts were surfaced as their own state (`TaskStatus.TIMEOUT` precedent). To be delivered in a follow-up PR. **Interim in this PR:** the task is patched `COMPLETED` so it leaves the error bucket immediately; the follow-up replaces that with the dedicated status.                       |
| 5.2 | Deschedule via direct API call vs. via the Bytes raw pipeline | **Do both.** Rationale (maintainer): in the future the raw files might be consumed by a boefje worker that signals these events to the outside.                                                                                                                                                                                              |
| 5.3 | Disable vs. delete schedules on OOI deletion                  | **Agreed as proposed:** disable on OOI deletion (keeps history, matches `process_rescheduling`), delete on explicit deschedule mimetype.                                                                                                                                                                                                     |
| 5.4 | Where the deschedule output is produced                       | **The boefje worker produces it** (not the boefje itself). This matches existing worker behaviour: on `ContainerError` the worker already uploads the container's stderr to Bytes when the boefje didn't save anything itself (`boefjes/boefjes/job_handler.py:94-109`). Verified against the code — the maintainer's impression is correct. |

## 5a. Resolved open questions

| #   | Question                                                                | Resolution                                                                                                                                                                                                                                                              |
| --- | ----------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 9.1 | Combined `openkat/deschedule` + `error/boefje` raw, or deschedule-only? | **Deschedule only.** It is not an error/crash. (The deschedule branch in `normalizer.py:87-100` fires before the error-skip, so a deschedule-only raw still reaches the schedule-deletion path.)                                                                        |
| 9.2 | Should these races be visible to ops users?                             | Possibly — a **filter and status value for them will be added in a later PR** (same follow-up family as §5.1). The main ops focus remains genuine boefje errors and debugging them.                                                                                     |
| 9.3 | Reuse `PATCH /schedules/{id}` or a new endpoint?                        | **A clean new API** — descheduling is a well-defined action, apart from a data-field update on the schedule. Implemented as `POST /schedules/deschedule` with `{"hash": ...}`: deletes the schedule (if any) and cancels its pending tasks; idempotent by construction. |

## 6. API / data-model impact

- **No schema migrations** in any of the three services.
- **New `TaskStatus` value** — deferred to a follow-up PR (decision §5.1,
  §9.2). This is an API-between-services change and touches Rocky task-list
  filters; scoped there.
- **New mula API endpoint for descheduling** (decision §5.9.3) — a clean,
  dedicated action rather than a `PATCH` on schedule fields. Consumed by
  the boefje worker in §4.2 step 4.
- **New write path boefjes → Bytes** for the hydration-failure meta/raw
  (mirrors the existing `ContainerError` stderr path, §5.4).

## 7. Testing

- `mula`: unit tests for `process_mutations` DELETE branch (schedules get
  disabled; already-disabled/missing schedules tolerated) and for the
  deschedule branch cancelling queued tasks — `make -C mula utest itest`.
- `boefjes`: unit tests for `pop_items` splitting `ObjectNotFoundException`
  vs `ValidationError`, asserting the Bytes calls and task patch —
  `make -C boefjes itest`.
- Bytes is untouched.
- `pre-commit run --files <changed files>` on everything.

## 8. Rollout / upgrade behaviour

All changes are backward compatible: no stored data changes, no queue
format changes. Existing `FAILED` tasks from before the upgrade stay as
they are. After upgrade, the race window closes progressively as
rescheduling and the new DELETE-path logic disable stale schedules.

## 9. Open questions

All original open questions were resolved by the maintainer on 2026-12-07 —
see §5a. Remaining follow-up work, not part of this PR:

1. **New `TaskStatus` value** for skipped/descheduled tasks (§5.1), plus the
   matching Rocky filter (§9.2) — one follow-up PR, mirroring how
   `TIMEOUT` was introduced.
2. **Follow-up issue** for the secondary race (OOI deleted _after_
   hydration, before output write) — non-goal here, see §2.
