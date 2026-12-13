-- Additive operational schema. Existing supplier/catalog rows are preserved.
CREATE TABLE IF NOT EXISTS schema_migrations (
 version INTEGER PRIMARY KEY, description TEXT NOT NULL, applied_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS device_models (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE CHECK(length(trim(name))>0)
);
CREATE TABLE IF NOT EXISTS devices (
 id INTEGER PRIMARY KEY,
 device_tag TEXT NOT NULL UNIQUE CHECK(length(trim(device_tag))>0),
 model_id INTEGER NOT NULL REFERENCES device_models(id), UNIQUE(id,model_id)
);
CREATE TABLE IF NOT EXISTS jobs (
 id INTEGER PRIMARY KEY,
 device_id INTEGER NOT NULL REFERENCES devices(id),
 model_id INTEGER NOT NULL REFERENCES device_models(id),
 customer_reference TEXT NOT NULL,
 authorized_scope TEXT, authorized_by TEXT, authorized_at TEXT,
 status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','completed')),
 created_at TEXT NOT NULL, completed_at TEXT,
 UNIQUE(id,model_id),
 FOREIGN KEY(device_id,model_id) REFERENCES devices(id,model_id),
 CHECK((authorized_scope IS NULL AND authorized_by IS NULL AND authorized_at IS NULL)
    OR (length(trim(authorized_scope))>0 AND length(trim(authorized_by))>0 AND authorized_at IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS job_access (
 token_hash TEXT PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
 actor TEXT NOT NULL CHECK(length(trim(actor))>0), revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS job_part_checks (
 job_id INTEGER NOT NULL, model_id INTEGER NOT NULL,
 part_id INTEGER NOT NULL REFERENCES parts(id),
 decision TEXT NOT NULL CHECK(decision IN ('fits','does_not_fit')),
 evidence TEXT NOT NULL CHECK(length(trim(evidence))>0), checked_by TEXT NOT NULL,
 checked_at TEXT NOT NULL, PRIMARY KEY(job_id,part_id),
 FOREIGN KEY(job_id,model_id) REFERENCES jobs(id,model_id)
);
CREATE TABLE IF NOT EXISTS inventory_locations (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS inventory_movements (
 id INTEGER PRIMARY KEY, location_id INTEGER NOT NULL REFERENCES inventory_locations(id),
 part_id INTEGER NOT NULL REFERENCES parts(id),
 quantity_delta INTEGER NOT NULL CHECK(typeof(quantity_delta)='integer' AND quantity_delta<>0),
 reason TEXT NOT NULL CHECK(length(trim(reason))>0), recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS inventory_reservations (
 job_id INTEGER NOT NULL REFERENCES jobs(id), location_id INTEGER NOT NULL REFERENCES inventory_locations(id),
 part_id INTEGER NOT NULL REFERENCES parts(id),
 quantity INTEGER NOT NULL CHECK(typeof(quantity)='integer' AND quantity>0),
 PRIMARY KEY(job_id,location_id,part_id)
);
CREATE VIEW IF NOT EXISTS van_inventory AS
 SELECT l.id AS location_id,l.name AS location,p.id AS part_id,p.part_type,
 COALESCE((SELECT SUM(quantity_delta) FROM inventory_movements m WHERE m.location_id=l.id AND m.part_id=p.id),0) AS on_hand,
 COALESCE((SELECT SUM(quantity) FROM inventory_reservations r WHERE r.location_id=l.id AND r.part_id=p.id),0) AS reserved,
 COALESCE((SELECT SUM(quantity_delta) FROM inventory_movements m WHERE m.location_id=l.id AND m.part_id=p.id),0)
 -COALESCE((SELECT SUM(quantity) FROM inventory_reservations r WHERE r.location_id=l.id AND r.part_id=p.id),0) AS available
 FROM inventory_locations l CROSS JOIN parts p;
CREATE TRIGGER IF NOT EXISTS inventory_no_shortage AFTER INSERT ON inventory_movements
BEGIN
 SELECT CASE WHEN (SELECT available FROM van_inventory WHERE location_id=NEW.location_id AND part_id=NEW.part_id)<0
 THEN RAISE(ABORT,'Inventory cannot fall below reserved stock or zero') END;
END;
CREATE TRIGGER IF NOT EXISTS reservation_no_shortage AFTER INSERT ON inventory_reservations
BEGIN
 SELECT CASE WHEN (SELECT available FROM van_inventory WHERE location_id=NEW.location_id AND part_id=NEW.part_id)<0
 THEN RAISE(ABORT,'Insufficient van stock') END;
END;
CREATE TRIGGER IF NOT EXISTS reservation_update_no_shortage AFTER UPDATE ON inventory_reservations
BEGIN
 SELECT CASE WHEN (SELECT available FROM van_inventory WHERE location_id=NEW.location_id AND part_id=NEW.part_id)<0
 THEN RAISE(ABORT,'Insufficient van stock') END;
END;
CREATE TRIGGER IF NOT EXISTS inventory_append_only_update BEFORE UPDATE ON inventory_movements
BEGIN SELECT RAISE(ABORT,'Record a correcting inventory movement instead'); END;
CREATE TRIGGER IF NOT EXISTS inventory_append_only_delete BEFORE DELETE ON inventory_movements
BEGIN SELECT RAISE(ABORT,'Record a correcting inventory movement instead'); END;
CREATE TABLE IF NOT EXISTS quotes (
 id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
 status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','approved')),
 revenue_cents INTEGER NOT NULL CHECK(typeof(revenue_cents)='integer' AND revenue_cents>=0),
 technician_cost_cents INTEGER CHECK(technician_cost_cents IS NULL OR (typeof(technician_cost_cents)='integer' AND technician_cost_cents>=0)),
 travel_cost_cents INTEGER CHECK(travel_cost_cents IS NULL OR (typeof(travel_cost_cents)='integer' AND travel_cost_cents>=0)),
 variable_overhead_cents INTEGER CHECK(variable_overhead_cents IS NULL OR (typeof(variable_overhead_cents)='integer' AND variable_overhead_cents>=0)),
 sourcing_shipping_cents INTEGER CHECK(sourcing_shipping_cents IS NULL OR (typeof(sourcing_shipping_cents)='integer' AND sourcing_shipping_cents>=0)),
 sourcing_tax_cents INTEGER CHECK(sourcing_tax_cents IS NULL OR (typeof(sourcing_tax_cents)='integer' AND sourcing_tax_cents>=0)),
 payment_fee_cents INTEGER CHECK(payment_fee_cents IS NULL OR (typeof(payment_fee_cents)='integer' AND payment_fee_cents>=0)),
 rework_reserve_cents INTEGER CHECK(rework_reserve_cents IS NULL OR (typeof(rework_reserve_cents)='integer' AND rework_reserve_cents>=0)),
 created_at TEXT NOT NULL, approved_at TEXT, UNIQUE(id,job_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_approved_quote_per_job ON quotes(job_id) WHERE status='approved';
CREATE TABLE IF NOT EXISTS quote_parts (
 quote_id INTEGER NOT NULL REFERENCES quotes(id), part_id INTEGER NOT NULL REFERENCES parts(id),
 quantity INTEGER NOT NULL CHECK(typeof(quantity)='integer' AND quantity>0),
 unit_cost_cents INTEGER CHECK(unit_cost_cents IS NULL OR (typeof(unit_cost_cents)='integer' AND unit_cost_cents>=0)),
 PRIMARY KEY(quote_id,part_id)
);
CREATE VIEW IF NOT EXISTS quote_financials AS
 SELECT q.*,
 CASE WHEN EXISTS(SELECT 1 FROM quote_parts p WHERE p.quote_id=q.id AND p.unit_cost_cents IS NULL)
 THEN NULL ELSE (SELECT SUM(quantity*unit_cost_cents) FROM quote_parts p WHERE p.quote_id=q.id) END AS parts_cost_cents,
 CASE WHEN NOT EXISTS(SELECT 1 FROM quote_parts p WHERE p.quote_id=q.id)
 OR EXISTS(SELECT 1 FROM quote_parts p WHERE p.quote_id=q.id AND p.unit_cost_cents IS NULL)
 THEN NULL ELSE revenue_cents
 -(SELECT SUM(quantity*unit_cost_cents) FROM quote_parts p WHERE p.quote_id=q.id)
 -technician_cost_cents-travel_cost_cents-variable_overhead_cents
 -sourcing_shipping_cents-sourcing_tax_cents-payment_fee_cents-rework_reserve_cents END AS projected_contribution_cents
 FROM quotes q;
CREATE TRIGGER IF NOT EXISTS quote_approval_checks BEFORE UPDATE OF status ON quotes
WHEN NEW.status='approved'
BEGIN
 SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM jobs j WHERE j.id=NEW.job_id AND j.authorized_scope IS NOT NULL AND j.status='open')
 THEN RAISE(ABORT,'Repair authorization is required') END;
 SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM quote_parts p WHERE p.quote_id=NEW.id)
 THEN RAISE(ABORT,'Quote needs parts') END;
 SELECT CASE WHEN EXISTS(SELECT 1 FROM quote_parts p WHERE p.quote_id=NEW.id
 AND NOT EXISTS(SELECT 1 FROM job_part_checks c WHERE c.job_id=NEW.job_id AND c.part_id=p.part_id AND c.decision='fits'))
 THEN RAISE(ABORT,'Every selected part must have an exact-job fit check') END;
 SELECT CASE WHEN NEW.technician_cost_cents IS NULL OR NEW.travel_cost_cents IS NULL
 OR NEW.variable_overhead_cents IS NULL OR NEW.sourcing_shipping_cents IS NULL
 OR NEW.sourcing_tax_cents IS NULL OR NEW.payment_fee_cents IS NULL OR NEW.rework_reserve_cents IS NULL
 OR EXISTS(SELECT 1 FROM quote_parts p WHERE p.quote_id=NEW.id AND p.unit_cost_cents IS NULL)
 THEN RAISE(ABORT,'Complete procurement, travel, labor and other budgeted costs first') END;
END;
CREATE TRIGGER IF NOT EXISTS quote_must_start_draft BEFORE INSERT ON quotes WHEN NEW.status<>'draft'
BEGIN SELECT RAISE(ABORT,'Create a draft then approve it'); END;
CREATE TRIGGER IF NOT EXISTS approved_quote_immutable BEFORE UPDATE ON quotes WHEN OLD.status='approved'
BEGIN SELECT RAISE(ABORT,'Approved quotes are immutable'); END;
CREATE TRIGGER IF NOT EXISTS approved_parts_insert BEFORE INSERT ON quote_parts
WHEN (SELECT status FROM quotes WHERE id=NEW.quote_id)='approved'
BEGIN SELECT RAISE(ABORT,'Approved quote parts are immutable'); END;
CREATE TRIGGER IF NOT EXISTS approved_parts_update BEFORE UPDATE ON quote_parts
WHEN (SELECT status FROM quotes WHERE id=OLD.quote_id)='approved' OR (SELECT status FROM quotes WHERE id=NEW.quote_id)='approved'
BEGIN SELECT RAISE(ABORT,'Approved quote parts are immutable'); END;
CREATE TRIGGER IF NOT EXISTS approved_parts_delete BEFORE DELETE ON quote_parts
WHEN (SELECT status FROM quotes WHERE id=OLD.quote_id)='approved'
BEGIN SELECT RAISE(ABORT,'Approved quote parts are immutable'); END;
CREATE TRIGGER IF NOT EXISTS job_device_immutable BEFORE UPDATE OF model_id,device_id ON jobs
BEGIN SELECT RAISE(ABORT,'Device identity is immutable; create a new job for a different device'); END;
CREATE TRIGGER IF NOT EXISTS approved_fit_immutable BEFORE UPDATE ON job_part_checks
WHEN EXISTS(SELECT 1 FROM quotes q JOIN quote_parts p ON p.quote_id=q.id WHERE q.job_id=OLD.job_id AND q.status='approved' AND p.part_id=OLD.part_id)
BEGIN SELECT RAISE(ABORT,'Cannot alter approved compatibility evidence'); END;
CREATE TRIGGER IF NOT EXISTS approved_fit_delete BEFORE DELETE ON job_part_checks
WHEN EXISTS(SELECT 1 FROM quotes q JOIN quote_parts p ON p.quote_id=q.id WHERE q.job_id=OLD.job_id AND q.status='approved' AND p.part_id=OLD.part_id)
BEGIN SELECT RAISE(ABORT,'Cannot delete approved compatibility evidence'); END;
CREATE TABLE IF NOT EXISTS resources (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS resource_weeks (
 resource_id INTEGER NOT NULL REFERENCES resources(id), week_start TEXT NOT NULL,
 available_minutes INTEGER NOT NULL CHECK(typeof(available_minutes)='integer' AND available_minutes>=0),
 fixed_cost_cents INTEGER CHECK(fixed_cost_cents IS NULL OR (typeof(fixed_cost_cents)='integer' AND fixed_cost_cents>=0)),
 PRIMARY KEY(resource_id,week_start)
);
CREATE TABLE IF NOT EXISTS appointments (
 id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
 resource_id INTEGER NOT NULL REFERENCES resources(id),
 start_utc INTEGER NOT NULL CHECK(typeof(start_utc)='integer'),
 repair_minutes INTEGER NOT NULL CHECK(typeof(repair_minutes)='integer' AND repair_minutes>0),
 travel_before_minutes INTEGER NOT NULL CHECK(typeof(travel_before_minutes)='integer' AND travel_before_minutes>=0),
 travel_after_minutes INTEGER NOT NULL CHECK(typeof(travel_after_minutes)='integer' AND travel_after_minutes>=0),
 location TEXT NOT NULL CHECK(length(trim(location))>0),
 status TEXT NOT NULL DEFAULT 'confirmed' CHECK(status IN ('confirmed','cancelled')),
 recorded_at TEXT NOT NULL,
 UNIQUE(job_id)
);
CREATE TRIGGER IF NOT EXISTS appointment_no_overlap_insert BEFORE INSERT ON appointments WHEN NEW.status='confirmed'
BEGIN
 SELECT CASE WHEN EXISTS(SELECT 1 FROM appointments a WHERE a.resource_id=NEW.resource_id AND a.status='confirmed'
 AND NEW.start_utc-NEW.travel_before_minutes*60 < a.start_utc+(a.repair_minutes+a.travel_after_minutes)*60
 AND NEW.start_utc+(NEW.repair_minutes+NEW.travel_after_minutes)*60 > a.start_utc-a.travel_before_minutes*60)
 THEN RAISE(ABORT,'Repair/travel time conflicts with an existing appointment') END;
END;
CREATE TRIGGER IF NOT EXISTS appointment_no_overlap_update BEFORE UPDATE ON appointments WHEN NEW.status='confirmed'
BEGIN
 SELECT CASE WHEN EXISTS(SELECT 1 FROM appointments a WHERE a.id<>NEW.id AND a.resource_id=NEW.resource_id AND a.status='confirmed'
 AND NEW.start_utc-NEW.travel_before_minutes*60 < a.start_utc+(a.repair_minutes+a.travel_after_minutes)*60
 AND NEW.start_utc+(NEW.repair_minutes+NEW.travel_after_minutes)*60 > a.start_utc-a.travel_before_minutes*60)
 THEN RAISE(ABORT,'Repair/travel time conflicts with an existing appointment') END;
END;
CREATE TABLE IF NOT EXISTS custody_events (
 id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
 event TEXT NOT NULL CHECK(event IN ('received','bench_transfer','returned')),
 actor TEXT NOT NULL, occurred_at TEXT NOT NULL, recorded_at TEXT NOT NULL,
 note TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS completion_checks (
 job_id INTEGER NOT NULL REFERENCES jobs(id),
 check_name TEXT NOT NULL CHECK(check_name IN ('power_on','repair_function','cosmetic_check','data_handling')),
 result TEXT NOT NULL CHECK(result IN ('pass','not_applicable')),
 evidence TEXT NOT NULL CHECK(length(trim(evidence))>0), actor TEXT NOT NULL,
 checked_at TEXT NOT NULL, PRIMARY KEY(job_id,check_name)
);
CREATE TRIGGER IF NOT EXISTS job_completion_checks BEFORE UPDATE OF status ON jobs WHEN NEW.status='completed'
BEGIN
 SELECT CASE WHEN NEW.authorized_scope IS NULL OR
 (SELECT COUNT(*) FROM completion_checks WHERE job_id=NEW.id)<>4 OR
 NOT EXISTS(SELECT 1 FROM custody_events WHERE job_id=NEW.id AND event='received')
 THEN RAISE(ABORT,'Authorized scope, device receipt and four completion checks are required') END;
END;
CREATE TABLE IF NOT EXISTS media_assets (
 id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
 private_path TEXT NOT NULL, sha256 TEXT NOT NULL CHECK(length(sha256)=64),
 registered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS media_permissions (
 asset_id INTEGER PRIMARY KEY REFERENCES media_assets(id),
 permission_reference TEXT NOT NULL CHECK(length(trim(permission_reference))>0),
 recorded_by TEXT NOT NULL, granted_at TEXT NOT NULL, revoked_at TEXT, revision TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS media_reviews (
 id INTEGER PRIMARY KEY, asset_id INTEGER NOT NULL REFERENCES media_assets(id),
 sha256 TEXT NOT NULL CHECK(length(sha256)=64), actor TEXT NOT NULL,
 privacy_findings TEXT NOT NULL CHECK(length(trim(privacy_findings))>0),
 technical_findings TEXT NOT NULL CHECK(length(trim(technical_findings))>0),
 decision TEXT NOT NULL CHECK(decision IN ('approved','rejected')), reviewed_at TEXT NOT NULL, permission_revision TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job_audit (
 id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
 actor TEXT NOT NULL, action TEXT NOT NULL, recorded_at TEXT NOT NULL
);
INSERT OR IGNORE INTO schema_migrations VALUES (1,'Operational reservations, inventory, intake and review evidence',strftime('%Y-%m-%dT%H:%M:%SZ','now'));

CREATE TRIGGER IF NOT EXISTS approved_scope_immutable BEFORE UPDATE OF authorized_scope,authorized_by,authorized_at ON jobs
WHEN EXISTS(SELECT 1 FROM quotes WHERE job_id=OLD.id AND status='approved')
BEGIN SELECT RAISE(ABORT,'Approved scope is immutable; open a new authorized job for changed work'); END;
CREATE TRIGGER IF NOT EXISTS approved_quote_no_delete BEFORE DELETE ON quotes WHEN OLD.status='approved'
BEGIN SELECT RAISE(ABORT,'Approved quote is immutable'); END;
CREATE TRIGGER IF NOT EXISTS custody_append_only_update BEFORE UPDATE ON custody_events
BEGIN SELECT RAISE(ABORT,'Custody events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS custody_append_only_delete BEFORE DELETE ON custody_events
BEGIN SELECT RAISE(ABORT,'Custody events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_append_only_update BEFORE UPDATE ON job_audit
BEGIN SELECT RAISE(ABORT,'Audit events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_append_only_delete BEFORE DELETE ON job_audit
BEGIN SELECT RAISE(ABORT,'Audit events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS media_review_append_only_update BEFORE UPDATE ON media_reviews
BEGIN SELECT RAISE(ABORT,'Register another review instead'); END;
CREATE TRIGGER IF NOT EXISTS media_review_append_only_delete BEFORE DELETE ON media_reviews
BEGIN SELECT RAISE(ABORT,'Register another review instead'); END;

CREATE TRIGGER IF NOT EXISTS device_identity_immutable BEFORE UPDATE OF device_tag,model_id ON devices
BEGIN SELECT RAISE(ABORT,'Device identity is immutable; register the correct device instead'); END;
CREATE INDEX IF NOT EXISTS inventory_ledger_lookup ON inventory_movements(location_id,part_id);
CREATE INDEX IF NOT EXISTS inventory_hold_lookup ON inventory_reservations(location_id,part_id);
CREATE INDEX IF NOT EXISTS appointment_resource_lookup ON appointments(resource_id,status,start_utc);
CREATE INDEX IF NOT EXISTS custody_job_lookup ON custody_events(job_id,occurred_at,id);
CREATE INDEX IF NOT EXISTS media_review_lookup ON media_reviews(asset_id,id);
CREATE INDEX IF NOT EXISTS job_audit_lookup ON job_audit(job_id,id);
CREATE TRIGGER IF NOT EXISTS completed_job_immutable BEFORE UPDATE ON jobs WHEN OLD.status='completed'
BEGIN SELECT RAISE(ABORT,'Completed intake records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS completed_check_immutable BEFORE UPDATE ON completion_checks
WHEN (SELECT status FROM jobs WHERE id=OLD.job_id)='completed'
BEGIN SELECT RAISE(ABORT,'Completed quality evidence is immutable'); END;
CREATE TRIGGER IF NOT EXISTS completed_check_no_delete BEFORE DELETE ON completion_checks
WHEN (SELECT status FROM jobs WHERE id=OLD.job_id)='completed'
BEGIN SELECT RAISE(ABORT,'Completed quality evidence is immutable'); END;
CREATE TRIGGER IF NOT EXISTS closed_job_no_booking_insert BEFORE INSERT ON appointments
WHEN NEW.status='confirmed' AND (SELECT status FROM jobs WHERE id=NEW.job_id)<>'open'
BEGIN SELECT RAISE(ABORT,'Cannot reserve a completed job'); END;
CREATE TRIGGER IF NOT EXISTS closed_job_no_booking_update BEFORE UPDATE ON appointments
WHEN NEW.status='confirmed' AND (SELECT status FROM jobs WHERE id=NEW.job_id)<>'open'
BEGIN SELECT RAISE(ABORT,'Cannot reserve a completed job'); END;
