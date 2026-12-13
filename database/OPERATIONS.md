# Local repair operations database

The catalog snapshot now also contains an operational schema. Open a copy of
`database/retailers.sqlite3` in DB Browser for SQLite to inspect the new tables.
The snapshot's operational tables are deliberately empty; zero ledger balances
mean no stock has been recorded, not a verified physical inventory count.

To initialize or add the schema to a working database from the repository root:

```sh
python3 scripts/database.py --db output/retailers.sqlite3
python3 scripts/operations_demo.py
python3 tests/validate_operations.py
```

Python 3.11+ standard library only. The demo uses a temporary database and synthetic
file standing in for media; it deletes everything on exit. It does not create real
appointments or publish content. The distributed database has no grant tokens.

## Preservation and administration

`initialize()` creates missing operational objects and records migration 1 without
deleting existing catalog or operational records. Reimports still preserve edited
catalog rows by default. `--update-existing` affects source catalog tables only.
Make a SQLite backup before upgrading an existing deployment. Keep operational
working databases under ignored `output/` or a separate private directory. The
`Operations` service refuses to use the Git-distributed snapshot as a working file
and sets a working file's POSIX permissions to owner-only (0600).

Do not copy real working databases, customer media, access tokens or permissions
into GitHub. The snapshot validation rejects any operational rows. This setup
supplies no encrypted storage, HTTPS server, staff login system, external scheduling,
route optimization, email/SMS delivery or automatic publication. Its access tests
cover the local service interface, not a deployed multiuser application.

## Owner setup and job access

The owner can register device configurations, provision jobs/grants, record actual
inventory receipts, configure van/technician resources and set weekly budgets.
These `Operations` methods are trusted administrative operations. A future server
must authenticate/authorize administrators before calling them; never map them to
unprotected endpoints. A resource represents one non-overlapping van/technician
schedule; model additional technicians/vehicles as separate resources.

Example syntax for an owner's private working copy (replace example values with
actual records; run only when you intend to create a job):

```python
# With PYTHONPATH=scripts or from a script beside operations.py:
from operations import Operations

shop = Operations('output/retailers.sqlite3')
model_id = shop.register_model('Exact model + regional variant + hardware configuration')
job_id, token = shop.create_job('Internal-device-tag', model_id, 'Private customer reference', 'Authorized staff ID')
job = shop.job(token)
job.authorize('Recorded customer-approved repair scope; authorization reference')
# Inspect the device and applicable official part specifications first:
# job.check_part(part_id, 'fits', 'Model/revision/connector checks and evidence reference')
# job.check_part(part_id, 'does_not_fit', 'Specific mismatch observed')
shop.close()
```

Use an internal asset tag, not a passcode or recovery key. A physical device can
have multiple separate jobs while retaining its identity. The model and identity
cannot be silently changed after registration. Customer names, full serial/IMEI
numbers and credentials are unnecessary for this minimal schema; keep sensitive
identity/authorization documents in a separately controlled system.

Each opaque random token is restricted to one job. Its hash, job and staff reference
are stored in `job_access`; plaintext tokens must be held privately by the caller.
`shop.revoke(token)` immediately disables existing sessions on their next operation.
A `JobSession` has no caller-selected job-ID parameter: details, appointments,
custody, logs and changes derive the job from the grant. Quote/media IDs are checked
against that job and produce the same denial for absent or unauthorized IDs.

This is a library boundary, not SQLite row-level security: anyone with raw SQL or
filesystem access can read the entire database. External users must never receive
SQL connections, file paths, the database file or administrative objects. Production
use requires authentication, transport security, protected backups, retention
rules and deployment review; this repository does not claim those are implemented.

## Quotes and compatibility

`job.draft_quote(revenue_cents, parts, **costs)` takes whole retail inventory units
as `(part_id, quantity, unit_cost_cents)` tuples. A part cost may be unknown while
in draft. Fractional usage of a retail pack should be handled through a deliberately
defined inventory unit before operational use; the older pricing-planner fractions
are not automatically converted into physical stock.

Required cost fields before approval:

- `technician_cost_cents`: budgeted technician expense, not the labor selling rate.
- `travel_cost_cents`: travel expense including travel wages/vehicle cost as applicable.
- `variable_overhead_cents`: per-job supplies/other variable expense not counted elsewhere.
- `sourcing_shipping_cents` and `sourcing_tax_cents`: nonrecoverable procurement costs.
- `payment_fee_cents` and `rework_reserve_cents`: budgeted fees and rework allowance.

Unknown is NULL; zero must be an explicitly confirmed assumption. Revenue is the
pretax customer quote, not pass-through sales tax collected. Do not double-count
recoverable tax, labor, travel or expenses included elsewhere. Draft views do not
turn incomplete costs into a claimed profit. The 26 catalog prices are dated source
observations, not automatically verified current delivered costs.

`job.approve_quote(quote_id, scope_confirmed=True)` requires recorded customer scope,
fit evidence for every selected part against the exact job's device configuration,
and complete budgeted costs. The scope flag is a staff attestation that this quote
matches the authorized work; no semantic analysis or digital customer signature is
implied. SQL triggers enforce fit/scope presence and completeness even when a client
tries to set Approved directly. Approved quotes and their fit/scope evidence are
immutable; new work needs a newly authorized job/quote, not edited approval history.
A quote can be approved for procurement even when a part is not yet in van stock.

## Van inventory

Supplier `stock_status` stays in `supplier_listings`. It is never counted as van
inventory. The owner records actual receiving, correction or loss movements with
`move_stock(location_id, part_id, signed_quantity, reason)`; every movement is dated
and append-only. Corrections are compensating movements.

`van_inventory` reports on-hand, reserved and available units per location/part.
`job.reserve_stock(location_id, part_id, quantity)` requires an approved quote and
cannot exceed its quantity or available stock. Multiple connections cannot allocate
the same last part. `release_stock()` frees holds; `consume_reserved_stock()` records
actual outflow while clearing that job's holds in the same transaction. Receipts and
reservations must be based on physical counts, not supplier availability.

## Reservations and weekly capacity

Configure weekly capacity with `set_week(resource_id, 'YYYY-MM-DD', available_minutes,
fixed_cost_cents)`. Dates must be Mondays in America/Los_Angeles. Available minutes
should already exclude breaks, training, administration and known unavailable time.
Do not enter 40 bookable hours solely because a nominal week is 40 paid hours.

A job books through `book(resource_id, timezone_aware_start, repair_minutes,
travel_before_minutes, travel_after_minutes, location)`. Dates need an explicit UTC
offset; use the correct offset for the date. Timestamps are stored as UTC epoch
seconds. Repair and travel duration estimates are explicit inputs, not inferred
from part names. A job has one active/cancelled appointment row; another `book`
updates it atomically, with the same conflict/capacity checks. Cancellation keeps
the row and adds an audit event; prior changes are noted in the job audit.

Occupied interval = `[start - travel_before, start + repair + travel_after)`.
Adjacent boundaries are allowed; intersecting intervals on one resource are rejected
by database insert/update triggers. Before accepting, the service also checks every
affected week's configured capacity inside `BEGIN IMMEDIATE`; a failed update rolls
back. Pre/post buffers represent travel allowances per visit, for example a return
to base, not an optimized shared route between customers. Enter them consistently.

`week_report(resource_id, monday, additional_minutes=...)` shows repair, travel,
scheduled/proposed minutes, over-capacity status and excess minutes. The additional
minutes argument is a scenario only; it never saves another appointment. Lowering
a week's available time flags existing overload instead of silently deleting jobs.
Week-spanning work is clipped to each week's Pacific boundaries without duplicating
time. Capacity does not certify opening hours or a legally permitted parking site.

## Projected revenue versus profit

`quote_financials` separates quoted pretax revenue from contribution after all
recorded job costs. Weekly reports subtract a separately entered weekly fixed-cost
budget (insurance, van financing/depreciation, software, owner/admin pay and other
fixed costs as applicable). Allocate a fixed cost to only one resource/week or use
a consistent allocation when operating more resources; do not subtract it again as
per-job variable overhead.

Reports use `projected_revenue_cents`, `projected_contribution_cents` and
`projected_profit_after_budgeted_costs_cents`. They are **budget projections**, not
collected cash, realized accounting profit, income-tax calculations or sales-tax
advice. Any unpriced appointment or unknown weekly fixed cost keeps the relevant
profit total NULL. Revenue/contribution are assigned to the week the repair starts;
travel spilling into another week contributes time there but not duplicate revenue.
There is no actual payment/reconciliation ledger in this extension.

## Intake, custody and completion

The token records the staff reference behind scope, checks and audit events.
`custody('received'|'bench_transfer'|'returned', timestamp, note)` requires a
chronological timeline that begins with receipt. Actual timestamps need offsets
and cannot be future. Return is blocked before completion. For a new repair visit,
open a new job linked to the same internal device identity.

Record a result and specific evidence for `power_on`, `repair_function`,
`cosmetic_check` and `data_handling`. Results can be pass or justified not-applicable.
`complete()` requires all four, authorized scope and recorded receipt. Completed
intake/quality evidence cannot be silently overwritten. This is a result log; the
software does not test hardware or inspect recovered files by itself.

## Actual-footage review evidence

`register_media(private_file_path)` hashes the actual file bytes and assigns a media
version to the authorized job. Keep the file outside Git and web-served directories.
`media_permission(asset_id, reference)` records a pointer to separately controlled
filming permission; recording repair authorization alone is insufficient.

After personally reviewing that exact version, call `review_media(asset_id,
privacy_findings, technical_findings, 'approved'|'rejected')`. Supply specific review
findings, not merely a blank checkbox. Reviews record the actor, timestamp, content
hash and current permission revision. A new permission revision invalidates an old
review even if both actions occur within one second.

`media_ready(asset_id)` rehashes current bytes and checks the most recent review and
active permission revision. Changed files, rejected reviews or revoked permission
block readiness. Register and review edited footage as a new asset/version. Readiness
is computed each time, not a permanent declaration that future footage is safe.

This does **not** identify private information automatically, validate the external
permission document, prove that staff watched the video or grant publishing access.
The file can change after a check; a future publisher must recheck and publish the
same reviewed bytes. The browser-only content planner's checkmarks remain separate
until an authenticated integration is built.
