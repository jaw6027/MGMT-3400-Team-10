# Changes based on Group-10-App-Feedback.xlsx

The worksheet **Group 10 Feedback**, cells B3–B7, was read as feedback evidence.
It was not treated as an independent authorization to publish, contact customers,
change access, invent operational records, or replace unrelated application files.
The implemented scope is the repository's database and its local service layer.

| Feedback | Database/service improvement | Boundary that remains |
|---|---|---|
| B3: save reservations; include repair, travel and existing appointments | Durable `appointments`, resource/week budgets, half-open occupied intervals including explicit pre/post travel, insert/update conflict triggers, transactional booking and cancellation | The public website form still previews requests. It has no authenticated server connection to these tables. Travel estimates are staff-entered, not calculated from maps. |
| B4: distinguish van inventory and supplier availability; reject wrong parts | Append-only inventory movements and job holds; on-hand/reserved/available view; no negative stock or duplicate allocation; job/model-specific fit evidence required by quote approval | No van stock is claimed until actual receipts are recorded. Fit evidence must be checked by staff against the exact device/configuration; a broad model-family string is not proof. |
| B5: travel, weekly hours, overload and revenue versus profit | Capacity reports count repair plus travel, split cross-week work, flag hypothetical overload, reject over-capacity acceptance and calculate projected revenue/contribution/profit after budgeted variable and weekly fixed costs | Figures are budget projections, not actual accounting profit. Unknown costs stay NULL; accepted appointment times are operator estimates. Existing static planning-price CSVs remain estimates. |
| B6: device identity, scope, custody, completion and job access | Stable `devices` and repeatable jobs, recorded customer scope, timestamped append-only custody/audit events, four evidence-backed completion checks, opaque hashed per-job grants with revocation and scoped service methods | Local SQLite has no native row-level authorization or built-in encryption here. Database/server owners can read the file. Administrative methods are trusted-owner only and must not be exposed as public routes. |
| B7: connect review to actual footage | Media file hashes, per-version human review findings/reviewer/time, permission references with independent revisions and revocation; readiness rechecks current bytes and permission | No automatic PII detection, verification of a consent document's authenticity or proof that a reviewer watched honestly. The original browser-only content planner is not connected to this service. |

All 26 existing parts/listings, supplier rows and model-specific pricing information
are preserved. The versioned SQLite snapshot includes the new schema with **empty
operational tables**. No customer details, actual custody events, tokens, media,
bookings or invented van inventory are committed to GitHub.

## Implemented files

- `sql/operations.sql`: additive operational tables, views, indexes and triggers.
- `scripts/database.py`: applies the operational schema during normal initialization.
- `scripts/operations.py`: trusted-owner administration and per-job service access.
- `scripts/operations_demo.py`: a complete, disposable synthetic demonstration.
- `tests/validate_operations.py`: migration, conflict, stock, fit, cost, access,
  custody, media-version and concurrency regressions.
- `database/OPERATIONS.md`: setup, data definitions, operation and integration limits.
- `database/VALIDATION.txt`: observed checks and demo output.

Schema migration 1 is additive and repeatable. Future schema changes should use a
new migration rather than silently replacing live operational tables. Back up any
existing working database before applying schema upgrades. Raw operational tables
are intentionally not imported from catalog CSVs or overwritten by reimports.
