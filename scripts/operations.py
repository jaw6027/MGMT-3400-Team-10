#!/usr/bin/env python3
"""Local operational service boundary. Keep owner methods off any public endpoint."""
import hashlib
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone, date
from pathlib import Path
from zoneinfo import ZoneInfo
from database import initialize, ROOT

PACIFIC=ZoneInfo('America/Los_Angeles')
COST_FIELDS=('technician_cost_cents','travel_cost_cents','variable_overhead_cents',
             'sourcing_shipping_cents','sourcing_tax_cents','payment_fee_cents','rework_reserve_cents')

def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')

def required(value):
    if not isinstance(value,str) or not value.strip():
        raise ValueError('A nonempty text value is required')
    return value.strip()

def integer(value,minimum=0):
    if type(value) is not int or value<minimum:
        raise ValueError(f'Expected integer >= {minimum}')
    return value

def instant(value):
    parsed=datetime.fromisoformat(required(value).replace('Z','+00:00'))
    if parsed.utcoffset() is None:
        raise ValueError('Timestamp must include a UTC offset')
    return parsed

def epoch(value):
    return int(instant(value).timestamp())

def file_hash(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

class AccessDenied(PermissionError):
    pass

class Operations:
    """Owner-only provisioning/reporting; initialize from CSVs before using.

    This library does not authenticate shop administrators or encrypt SQLite.
    Possession of a job token grants access only to that job through JobSession.
    """
    def __init__(self,path):
        self.path=Path(path)
        if not self.path.is_file():raise FileNotFoundError('Initialize a working database first')
        if self.path.resolve()==(ROOT/'database/retailers.sqlite3').resolve():
            raise ValueError('Use an ignored private working copy; never put operational customer records in the Git snapshot')
        self.path.chmod(0o600)
        self._db=sqlite3.connect(path,isolation_level=None,timeout=10)
        self._db.row_factory=sqlite3.Row
        self._db.execute('PRAGMA foreign_keys=ON')
        self._db.execute('PRAGMA busy_timeout=10000')

    def close(self):
        self._db.close()

    @contextmanager
    def transaction(self):
        self._db.execute('BEGIN IMMEDIATE')
        try:
            yield self._db
            self._db.execute('COMMIT')
        except BaseException:
            self._db.execute('ROLLBACK')
            raise

    def register_model(self,name):
        name=required(name)
        with self.transaction() as db:
            db.execute('INSERT INTO device_models(name) VALUES (?) ON CONFLICT(name) DO NOTHING',(name,))
            return db.execute('SELECT id FROM device_models WHERE name=?',(name,)).fetchone()[0]

    def create_job(self,device_tag,model_id,customer_reference,actor):
        with self.transaction() as db:
            tag=required(device_tag);integer(model_id,1)
            db.execute('INSERT INTO devices(device_tag,model_id) VALUES (?,?) ON CONFLICT(device_tag) DO NOTHING',(tag,model_id))
            device=db.execute('SELECT id,model_id FROM devices WHERE device_tag=?',(tag,)).fetchone()
            if device['model_id']!=model_id:raise ValueError('Existing device tag belongs to a different exact model')
            job_id=db.execute('INSERT INTO jobs(device_id,model_id,customer_reference,created_at) VALUES (?,?,?,?)',
                              (device['id'],model_id,required(customer_reference),now())).lastrowid
            return job_id,self._grant(db,job_id,actor)

    def _grant(self,db,job_id,actor):
        token=secrets.token_urlsafe(32)
        db.execute('INSERT INTO job_access(token_hash,job_id,actor) VALUES (?,?,?)',
                   (hashlib.sha256(token.encode()).hexdigest(),job_id,required(actor)))
        return token

    def grant_job(self,job_id,actor):
        with self.transaction() as db:
            return self._grant(db,integer(job_id,1),actor)

    def revoke(self,token):
        with self.transaction() as db:
            db.execute('UPDATE job_access SET revoked_at=? WHERE token_hash=?',
                       (now(),hashlib.sha256(required(token).encode()).hexdigest()))

    def job(self,token):
        session=JobSession(self,required(token))
        session._identity(self._db)
        return session

    def register_location(self,name):
        with self.transaction() as db:
            return db.execute('INSERT INTO inventory_locations(name) VALUES (?)',(required(name),)).lastrowid

    def move_stock(self,location_id,part_id,delta,reason):
        if type(delta) is not int or delta==0:
            raise ValueError('Nonzero integer movement required')
        with self.transaction() as db:
            db.execute('INSERT INTO inventory_movements(location_id,part_id,quantity_delta,reason,recorded_at) VALUES (?,?,?,?,?)',
                       (integer(location_id,1),integer(part_id,1),delta,required(reason),now()))

    def inventory(self,location_id):
        return [dict(r) for r in self._db.execute('SELECT * FROM van_inventory WHERE location_id=? ORDER BY part_id',(integer(location_id,1),))]

    def register_resource(self,name):
        with self.transaction() as db:
            return db.execute('INSERT INTO resources(name) VALUES (?)',(required(name),)).lastrowid

    def set_week(self,resource_id,week_start,available_minutes,fixed_cost_cents=None):
        start=date.fromisoformat(week_start)
        if start.weekday()!=0:
            raise ValueError('Week starts on a Monday in America/Los_Angeles')
        integer(available_minutes)
        if fixed_cost_cents is not None:integer(fixed_cost_cents)
        with self.transaction() as db:
            db.execute('''INSERT INTO resource_weeks VALUES (?,?,?,?)
                          ON CONFLICT(resource_id,week_start) DO UPDATE SET
                          available_minutes=excluded.available_minutes,fixed_cost_cents=excluded.fixed_cost_cents''',
                       (integer(resource_id,1),start.isoformat(),available_minutes,fixed_cost_cents))

    def week_report(self,resource_id,week_start,additional_minutes=0):
        integer(resource_id,1);integer(additional_minutes)
        start=date.fromisoformat(week_start)
        if start.weekday()!=0:raise ValueError('Week must start Monday')
        lower=int(datetime.combine(start,datetime.min.time(),PACIFIC).timestamp())
        upper=int(datetime.combine(start+timedelta(days=7),datetime.min.time(),PACIFIC).timestamp())
        budget=self._db.execute('SELECT * FROM resource_weeks WHERE resource_id=? AND week_start=?',(resource_id,week_start)).fetchone()
        rows=self._db.execute('''SELECT a.*,q.revenue_cents,q.projected_contribution_cents
                   FROM appointments a LEFT JOIN quote_financials q ON q.job_id=a.job_id AND q.status='approved'
                   WHERE a.resource_id=? AND a.status='confirmed'
                     AND a.start_utc-a.travel_before_minutes*60 < ?
                     AND a.start_utc+(a.repair_minutes+a.travel_after_minutes)*60 > ?''',(resource_id,upper,lower)).fetchall()
        def clipped(left,right):return max(0,min(right,upper)-max(left,lower))
        repair_seconds=sum(clipped(r['start_utc'],r['start_utc']+r['repair_minutes']*60) for r in rows)
        occupied_seconds=sum(clipped(r['start_utc']-r['travel_before_minutes']*60,r['start_utc']+(r['repair_minutes']+r['travel_after_minutes'])*60) for r in rows)
        occupied=(occupied_seconds+59)//60
        # Revenue recognized in the week a repair starts, not again for travel spillover.
        starting=[r for r in rows if lower<=r['start_utc']<upper]
        complete=all(r['revenue_cents'] is not None and r['projected_contribution_cents'] is not None for r in starting)
        contribution=sum(r['projected_contribution_cents'] for r in starting) if complete else None
        revenue=sum(r['revenue_cents'] for r in starting) if complete else None
        fixed=budget['fixed_cost_cents'] if budget else None
        available=budget['available_minutes'] if budget else None
        return dict(week_start=week_start,timezone='America/Los_Angeles',available_minutes=available,
                    repair_minutes=(repair_seconds+59)//60,travel_minutes=(occupied_seconds-repair_seconds+59)//60,
                    scheduled_minutes=occupied,proposed_minutes=occupied+additional_minutes,
                    over_capacity=None if available is None else occupied+additional_minutes>available,
                    projected_revenue_cents=revenue,projected_contribution_cents=contribution,
                    weekly_fixed_cost_cents=fixed,
                    projected_profit_after_budgeted_costs_cents=None if contribution is None or fixed is None else contribution-fixed,
                    financial_status='budget_projection_not_actual_profit',
                    over_capacity_minutes=None if available is None else max(0,occupied+additional_minutes-available))

class JobSession:
    def __init__(self,store,token):
        self._store=store
        self._token_hash=hashlib.sha256(token.encode()).hexdigest()

    def _identity(self,db):
        row=db.execute('SELECT job_id,actor FROM job_access WHERE token_hash=? AND revoked_at IS NULL',(self._token_hash,)).fetchone()
        if row is None:raise AccessDenied('Job access denied')
        return row['job_id'],row['actor']

    def _audit(self,db,identity,action):
        db.execute('INSERT INTO job_audit(job_id,actor,action,recorded_at) VALUES (?,?,?,?)',(*identity,action,now()))

    def _owned(self,db,table,ident,job_id):
        # Table names come only from this module, never user input.
        row=db.execute(f'SELECT * FROM {table} WHERE id=? AND job_id=?',(integer(ident,1),job_id)).fetchone()
        if row is None:raise AccessDenied('Job access denied')
        return row

    def details(self):
        db=self._store._db;job_id,_=self._identity(db)
        return dict(db.execute('SELECT j.*,d.device_tag FROM jobs j JOIN devices d ON d.id=j.device_id WHERE j.id=?',(job_id,)).fetchone())

    def authorize(self,scope):
        with self._store.transaction() as db:
            identity=self._identity(db)
            db.execute('UPDATE jobs SET authorized_scope=?,authorized_by=?,authorized_at=? WHERE id=?',
                       (required(scope),identity[1],now(),identity[0]))
            self._audit(db,identity,'customer_scope_authorization_recorded')

    def check_part(self,part_id,decision,evidence):
        if decision not in ('fits','does_not_fit'):raise ValueError('Invalid fit decision')
        with self._store.transaction() as db:
            identity=self._identity(db)
            model=db.execute('SELECT model_id FROM jobs WHERE id=?',(identity[0],)).fetchone()[0]
            db.execute('''INSERT INTO job_part_checks VALUES (?,?,?,?,?,?,?) ON CONFLICT(job_id,part_id)
                          DO UPDATE SET decision=excluded.decision,evidence=excluded.evidence,
                          checked_by=excluded.checked_by,checked_at=excluded.checked_at''',
                       (identity[0],model,integer(part_id,1),decision,required(evidence),identity[1],now()))
            self._audit(db,identity,'part_compatibility_checked')

    def draft_quote(self,revenue_cents,parts,**costs):
        integer(revenue_cents)
        if set(costs)-set(COST_FIELDS):raise ValueError('Unknown cost field')
        values=[costs.get(field) for field in COST_FIELDS]
        for value in values:
            if value is not None:integer(value)
        with self._store.transaction() as db:
            identity=self._identity(db)
            quote_id=db.execute(f'''INSERT INTO quotes(job_id,revenue_cents,{','.join(COST_FIELDS)},created_at)
                           VALUES ({','.join('?' for _ in range(10))})''',(identity[0],revenue_cents,*values,now())).lastrowid
            for part_id,quantity,unit_cost in parts:
                if unit_cost is not None:integer(unit_cost)
                db.execute('INSERT INTO quote_parts VALUES (?,?,?,?)',
                           (quote_id,integer(part_id,1),integer(quantity,1),unit_cost))
            self._audit(db,identity,'quote_drafted')
            return quote_id

    def quote(self,quote_id):
        db=self._store._db;job_id,_=self._identity(db)
        return dict(self._owned(db,'quote_financials',quote_id,job_id))

    def approve_quote(self,quote_id,scope_confirmed=False):
        if scope_confirmed is not True:raise ValueError('Confirm selected parts/work match the customer-authorized scope')
        with self._store.transaction() as db:
            identity=self._identity(db);self._owned(db,'quotes',quote_id,identity[0])
            db.execute("UPDATE quotes SET status='approved',approved_at=? WHERE id=? AND job_id=?",(now(),quote_id,identity[0]))
            self._audit(db,identity,'quote_approved_with_scope_confirmation')

    def reserve_stock(self,location_id,part_id,quantity):
        integer(location_id,1);integer(part_id,1);integer(quantity,1)
        with self._store.transaction() as db:
            identity=self._identity(db)
            allowed=db.execute('''SELECT p.quantity FROM quote_parts p JOIN quotes q ON q.id=p.quote_id
                            WHERE q.job_id=? AND q.status='approved' AND p.part_id=?''',(identity[0],part_id)).fetchone()
            held=db.execute('''SELECT COALESCE(SUM(quantity),0) FROM inventory_reservations
                            WHERE job_id=? AND part_id=? AND location_id<>?''',(identity[0],part_id,location_id)).fetchone()[0]
            if allowed is None or held+quantity>allowed[0]:raise ValueError('Reservation exceeds approved part quantity')
            db.execute('''INSERT INTO inventory_reservations VALUES (?,?,?,?) ON CONFLICT(job_id,location_id,part_id)
                          DO UPDATE SET quantity=excluded.quantity''',(identity[0],location_id,part_id,quantity))
            self._audit(db,identity,'van_stock_reserved')

    def consume_reserved_stock(self):
        with self._store.transaction() as db:
            identity=self._identity(db)
            rows=db.execute('SELECT * FROM inventory_reservations WHERE job_id=?',(identity[0],)).fetchall()
            db.execute('DELETE FROM inventory_reservations WHERE job_id=?',(identity[0],))
            for r in rows:
                db.execute('INSERT INTO inventory_movements(location_id,part_id,quantity_delta,reason,recorded_at) VALUES (?,?,?,?,?)',
                           (r['location_id'],r['part_id'],-r['quantity'],f'Consumed on job {identity[0]}',now()))
            self._audit(db,identity,'reserved_stock_consumed')

    def release_stock(self):
        with self._store.transaction() as db:
            identity=self._identity(db)
            db.execute('DELETE FROM inventory_reservations WHERE job_id=?',(identity[0],))
            self._audit(db,identity,'stock_reservation_released')

    def book(self,resource_id,start,repair_minutes,travel_before_minutes,travel_after_minutes,location):
        integer(resource_id,1);integer(repair_minutes,1);integer(travel_before_minutes);integer(travel_after_minutes)
        if repair_minutes+travel_before_minutes+travel_after_minutes>10080:raise ValueError('Use reservations shorter than one week')
        start_utc=epoch(start)
        with self._store.transaction() as db:
            identity=self._identity(db)
            if db.execute('SELECT status FROM jobs WHERE id=?',(identity[0],)).fetchone()[0]!='open':raise ValueError('Cannot book a completed job')
            db.execute('''INSERT INTO appointments(job_id,resource_id,start_utc,repair_minutes,travel_before_minutes,
                          travel_after_minutes,location,status,recorded_at) VALUES (?,?,?,?,?,?,?,'confirmed',?)
                          ON CONFLICT(job_id) DO UPDATE SET resource_id=excluded.resource_id,start_utc=excluded.start_utc,
                          repair_minutes=excluded.repair_minutes,travel_before_minutes=excluded.travel_before_minutes,
                          travel_after_minutes=excluded.travel_after_minutes,location=excluded.location,status='confirmed',recorded_at=excluded.recorded_at''',
                       (identity[0],resource_id,start_utc,repair_minutes,travel_before_minutes,travel_after_minutes,required(location),now()))
            first=datetime.fromtimestamp(start_utc-travel_before_minutes*60,PACIFIC).date()
            last=datetime.fromtimestamp(start_utc+(repair_minutes+travel_after_minutes)*60-1,PACIFIC).date()
            week=first-timedelta(days=first.weekday())
            while week<=last:
                report=self._store.week_report(resource_id,week.isoformat())
                if report['available_minutes'] is None:raise ValueError('Configure weekly resource capacity before accepting reservations')
                if report['over_capacity']:raise ValueError('Reservation exceeds available weekly repair/travel capacity')
                week+=timedelta(days=7)
            self._audit(db,identity,'reservation_saved')

    def appointments(self):
        db=self._store._db;job_id,_=self._identity(db)
        return [dict(r) for r in db.execute('SELECT * FROM appointments WHERE job_id=?',(job_id,))]

    def cancel_booking(self):
        with self._store.transaction() as db:
            identity=self._identity(db)
            db.execute("UPDATE appointments SET status='cancelled' WHERE job_id=?",(identity[0],))
            self._audit(db,identity,'reservation_cancelled')

    def custody(self,event,occurred_at,note):
        occurred=instant(occurred_at)
        if occurred>datetime.now(timezone.utc):raise ValueError('Custody cannot be recorded in the future')
        with self._store.transaction() as db:
            identity=self._identity(db)
            last=db.execute('SELECT occurred_at,event FROM custody_events WHERE job_id=? ORDER BY occurred_at DESC,id DESC LIMIT 1',(identity[0],)).fetchone()
            stamp=occurred.astimezone(timezone.utc).isoformat(timespec='seconds')
            if last and stamp<last['occurred_at']:raise ValueError('Custody events must be chronological')
            if (last is None and event!='received') or (last and (last['event']=='returned' or event=='received')):
                raise ValueError('Custody starts with receipt and ends with return')
            if event=='returned' and db.execute('SELECT status FROM jobs WHERE id=?',(identity[0],)).fetchone()[0]!='completed':
                raise ValueError('Complete quality checks before return')
            db.execute('INSERT INTO custody_events(job_id,event,actor,occurred_at,recorded_at,note) VALUES (?,?,?,?,?,?)',
                       (identity[0],event,identity[1],stamp,now(),required(note)))
            self._audit(db,identity,'custody_'+event)

    def record_check(self,name,result,evidence):
        with self._store.transaction() as db:
            identity=self._identity(db)
            db.execute('''INSERT INTO completion_checks VALUES (?,?,?,?,?,?) ON CONFLICT(job_id,check_name)
                       DO UPDATE SET result=excluded.result,evidence=excluded.evidence,actor=excluded.actor,checked_at=excluded.checked_at''',
                       (identity[0],name,result,required(evidence),identity[1],now()))
            self._audit(db,identity,'completion_check_recorded')

    def complete(self):
        with self._store.transaction() as db:
            identity=self._identity(db)
            db.execute("UPDATE jobs SET status='completed',completed_at=? WHERE id=?",(now(),identity[0]))
            self._audit(db,identity,'job_completed')

    def log(self):
        db=self._store._db;job_id,_=self._identity(db)
        return dict(custody=[dict(r) for r in db.execute('SELECT * FROM custody_events WHERE job_id=? ORDER BY occurred_at,id',(job_id,))],
                    checks=[dict(r) for r in db.execute('SELECT * FROM completion_checks WHERE job_id=?',(job_id,))],
                    audit=[dict(r) for r in db.execute('SELECT * FROM job_audit WHERE job_id=? ORDER BY id',(job_id,))])

    def register_media(self,path):
        path=Path(path).resolve();digest=file_hash(path)
        with self._store.transaction() as db:
            identity=self._identity(db)
            asset=db.execute('INSERT INTO media_assets(job_id,private_path,sha256,registered_at) VALUES (?,?,?,?)',
                             (identity[0],str(path),digest,now())).lastrowid
            self._audit(db,identity,'media_version_registered')
            return asset

    def media_permission(self,asset_id,permission_reference):
        with self._store.transaction() as db:
            identity=self._identity(db);self._owned(db,'media_assets',asset_id,identity[0])
            db.execute('''INSERT INTO media_permissions VALUES (?,?,?,?,NULL,?) ON CONFLICT(asset_id)
                          DO UPDATE SET permission_reference=excluded.permission_reference,
                          recorded_by=excluded.recorded_by,granted_at=excluded.granted_at,revoked_at=NULL,revision=excluded.revision''',
                       (asset_id,required(permission_reference),identity[1],now(),secrets.token_hex(16)))
            self._audit(db,identity,'media_permission_recorded')

    def revoke_media_permission(self,asset_id):
        with self._store.transaction() as db:
            identity=self._identity(db);self._owned(db,'media_assets',asset_id,identity[0])
            db.execute('UPDATE media_permissions SET revoked_at=? WHERE asset_id=?',(now(),asset_id))
            self._audit(db,identity,'media_permission_revoked')

    def review_media(self,asset_id,privacy_findings,technical_findings,decision):
        if decision not in ('approved','rejected'):raise ValueError('Invalid review decision')
        with self._store.transaction() as db:
            identity=self._identity(db);asset=self._owned(db,'media_assets',asset_id,identity[0])
            if file_hash(asset['private_path'])!=asset['sha256']:raise ValueError('Footage changed: register a new version and review it')
            permission=db.execute('SELECT revision FROM media_permissions WHERE asset_id=? AND revoked_at IS NULL',(asset_id,)).fetchone()
            if permission is None:raise ValueError('Record active footage permission before review')
            db.execute('INSERT INTO media_reviews(asset_id,sha256,actor,privacy_findings,technical_findings,decision,reviewed_at,permission_revision) VALUES (?,?,?,?,?,?,?,?)',
                       (asset_id,asset['sha256'],identity[1],required(privacy_findings),required(technical_findings),decision,now(),permission['revision']))
            self._audit(db,identity,'actual_media_version_review_recorded')

    def media_ready(self,asset_id):
        db=self._store._db;identity=self._identity(db);asset=self._owned(db,'media_assets',asset_id,identity[0])
        permission=db.execute('SELECT * FROM media_permissions WHERE asset_id=? AND revoked_at IS NULL',(asset_id,)).fetchone()
        review=db.execute('SELECT * FROM media_reviews WHERE asset_id=? ORDER BY id DESC LIMIT 1',(asset_id,)).fetchone()
        try:current_hash=file_hash(asset['private_path'])
        except OSError:return False
        return bool(permission and review and review['decision']=='approved' and review['sha256']==asset['sha256']
                    and review['permission_revision']==permission['revision'] and current_hash==asset['sha256'])
