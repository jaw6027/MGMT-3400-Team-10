#!/usr/bin/env python3
"""Integration/regression checks. All operational records below are synthetic and temporary."""
import hashlib
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from database import initialize, TABLES
from operations import Operations, AccessDenied, epoch, COST_FIELDS

COSTS=dict(zip(COST_FIELDS,(4500,1000,1000,500,0,500,1000)))
WEEK='2026-12-14'

class OperationalTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/'test.sqlite3'
        initialize(self.path)
        self.store=Operations(self.path)
        self.model=self.store.register_model('SYNTHETIC exact device configuration')
        self.job_a,self.token_a=self.store.create_job('TEST-A',self.model,'synthetic-customer-A','test-technician-A')
        self.job_b,self.token_b=self.store.create_job('TEST-B',self.model,'synthetic-customer-B','test-technician-B')
        self.a=self.store.job(self.token_a);self.b=self.store.job(self.token_b)
        self.resource=self.store.register_resource('SYNTHETIC van/technician')
        self.store.set_week(self.resource,WEEK,2400,2000)
        self.location=self.store.register_location('SYNTHETIC van inventory')

    def tearDown(self):
        self.store.close();self.tmp.cleanup()

    def approved(self,session,part=101):
        session.authorize('Synthetic authorized test part replacement only')
        session.check_part(part,'fits','Synthetic inspection: exact model, revision, connector and specification matched')
        quote=session.draft_quote(25000,[(part,1,10000)],**COSTS)
        session.approve_quote(quote,scope_confirmed=True)
        return quote

    def test_additive_repeat_import_preserves_catalog_and_jobs(self):
        with sqlite3.connect(self.path) as db:
            before={t:db.execute(f'SELECT * FROM {t} ORDER BY 1,2').fetchall() for t in TABLES}
            db.execute("UPDATE suppliers SET notes='Preserved operational deployment edit' WHERE id=1")
        initialize(self.path)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM schema_migrations').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT notes FROM suppliers WHERE id=1').fetchone()[0],'Preserved operational deployment edit')
            for table in TABLES[1:]:self.assertEqual(db.execute(f'SELECT * FROM {table} ORDER BY 1,2').fetchall(),before[table])
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_upgrade_legacy_catalog_database_preserves_existing_transactions(self):
        legacy=Path(self.tmp.name)/'legacy.sqlite3'
        with sqlite3.connect(legacy) as db:
            db.executescript((Path(__file__).resolve().parents[1]/'sql/schema.sql').read_text())
            db.execute("INSERT INTO suppliers(id,website,name,source_url,notes) VALUES (1,'https://example.invalid/legacy','SYNTHETIC prior edit','https://example.invalid/legacy','Keep this old note')")
            db.execute("INSERT INTO parts VALUES (101,'mobile devices','SYNTHETIC','Legacy exact model','Legacy component','new','test')")
            db.execute("INSERT INTO purchases(id,supplier_id,order_reference,order_date,currency,total_cents) VALUES (1,1,'SYNTHETIC-LEGACY','2026-11-01','USD',12345)")
        initialize(legacy)
        initialize(legacy)
        with sqlite3.connect(legacy) as db:
            self.assertEqual(db.execute('SELECT notes FROM suppliers WHERE id=1').fetchone()[0],'Keep this old note')
            self.assertEqual(db.execute('SELECT compatible_model FROM parts WHERE id=101').fetchone()[0],'Legacy exact model')
            self.assertEqual(db.execute('SELECT total_cents FROM purchases WHERE id=1').fetchone()[0],12345)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],0)
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_exact_job_authorization_and_revocation(self):
        quote_a=self.approved(self.a)
        quote_b=self.approved(self.b)
        self.assertEqual(self.a.details()['device_tag'],'TEST-A')
        with self.assertRaises(AccessDenied):self.a.quote(quote_b)
        with self.assertRaises(AccessDenied):self.b.approve_quote(quote_a,True)
        with self.assertRaises(AccessDenied):self.store.job(self.token_a+"' OR 1=1--")
        self.assertEqual(len(self.b.log()['audit']),4)
        # Tokens are stored as hashes, not plaintext.
        hashes=[r[0] for r in self.store._db.execute('SELECT token_hash FROM job_access')]
        self.assertNotIn(self.token_a,hashes)
        self.store.revoke(self.token_a)
        with self.assertRaises(AccessDenied):self.a.details()
        self.assertEqual(self.b.details()['id'],self.job_b)

    def test_quote_blocks_mismatch_missing_evidence_and_incomplete_costs(self):
        quote=self.a.draft_quote(25000,[(101,1,10000)],**COSTS)
        with self.assertRaises(sqlite3.IntegrityError):self.a.approve_quote(quote,True)
        self.a.authorize('Synthetic repair scope')
        with self.assertRaises(sqlite3.IntegrityError):self.a.approve_quote(quote,True)
        self.a.check_part(101,'does_not_fit','Wrong connector on synthetic example')
        with self.assertRaises(sqlite3.IntegrityError):self.a.approve_quote(quote,True)
        self.a.check_part(101,'fits','Corrected synthetic exact-model inspection evidence')
        self.a.approve_quote(quote,True)
        with self.assertRaises(sqlite3.IntegrityError):self.a.check_part(101,'does_not_fit','Attempt to mutate historical approved fit')
        with self.assertRaises(sqlite3.IntegrityError):self.a.authorize('Different unapproved scope')
        incomplete=self.b.draft_quote(25000,[(101,1,None)])
        self.assertIsNone(self.b.quote(incomplete)['projected_contribution_cents'])
        self.assertIsNone(self.b.quote(incomplete)['parts_cost_cents'])
        self.b.authorize('Synthetic repair');self.b.check_part(101,'fits','Synthetic inspection')
        with self.assertRaises(sqlite3.IntegrityError):self.b.approve_quote(incomplete,True)
        with self.assertRaises(sqlite3.IntegrityError):
            self.store._db.execute("INSERT INTO quotes(job_id,status,revenue_cents,created_at) VALUES (?,'approved',1,'test')",(self.job_b,))
        with self.assertRaises(sqlite3.IntegrityError):self.store._db.execute('UPDATE quote_parts SET unit_cost_cents=1 WHERE quote_id=?',(quote,))

    def test_van_stock_is_separate_reserved_and_consumed(self):
        self.approved(self.a);self.approved(self.b)
        stock=lambda:next(r for r in self.store.inventory(self.location) if r['part_id']==101)
        self.assertEqual(stock()['on_hand'],0)
        self.assertEqual(self.store._db.execute('SELECT stock_status FROM supplier_listings WHERE part_id=101').fetchone()[0],'ready_to_ship')
        self.store.move_stock(self.location,101,1,'Synthetic receiving count')
        self.a.reserve_stock(self.location,101,1)
        self.assertEqual((stock()['on_hand'],stock()['reserved'],stock()['available']),(1,1,0))
        with self.assertRaises(sqlite3.IntegrityError):self.b.reserve_stock(self.location,101,1)
        with self.assertRaises(sqlite3.IntegrityError):self.store.move_stock(self.location,101,-1,'Would consume another job hold')
        self.a.consume_reserved_stock()
        self.assertEqual((stock()['on_hand'],stock()['reserved'],stock()['available']),(0,0,0))
        with self.assertRaises(sqlite3.IntegrityError):self.store.move_stock(self.location,101,-1,'Impossible negative stock')

    def test_reservations_include_travel_and_updates_rollback(self):
        self.a.book(self.resource,'2026-12-14T10:00:00-08:00',60,15,15,'Synthetic stop A')
        with self.assertRaises(sqlite3.IntegrityError):self.b.book(self.resource,'2026-12-14T11:00:00-08:00',30,0,0,'Synthetic stop B')
        self.b.book(self.resource,'2026-12-14T11:15:00-08:00',30,0,0,'Synthetic stop B')
        with self.assertRaises(sqlite3.IntegrityError):self.a.book(self.resource,'2026-12-14T11:30:00-08:00',30,0,0,'Conflict')
        self.assertEqual(self.a.appointments()[0]['start_utc'],epoch('2026-12-14T10:00:00-08:00'))
        self.a.cancel_booking()
        self.assertEqual(self.b.appointments()[0]['status'],'confirmed')
        self.assertEqual(self.store.week_report(self.resource,WEEK)['scheduled_minutes'],30)
        with self.assertRaises(ValueError):self.a.book(self.resource,'2026-12-14T09:00:00',30,0,0,'Missing offset')

    def test_capacity_scenarios_and_known_cost_profit(self):
        self.approved(self.a)
        self.a.book(self.resource,'2026-12-14T10:00:00-08:00',60,15,15,'Synthetic van stop')
        report=self.store.week_report(self.resource,WEEK)
        self.assertEqual((report['repair_minutes'],report['travel_minutes'],report['scheduled_minutes']),(60,30,90))
        self.assertEqual(report['projected_revenue_cents'],25000)
        self.assertEqual(report['projected_contribution_cents'],6500)
        self.assertEqual(report['projected_profit_after_budgeted_costs_cents'],4500)
        self.store.set_week(self.resource,WEEK,100,None)
        proposed=self.store.week_report(self.resource,WEEK,20)
        self.assertTrue(proposed['over_capacity']);self.assertEqual(proposed['over_capacity_minutes'],10)
        self.assertIsNone(proposed['projected_profit_after_budgeted_costs_cents'])
        with self.assertRaises(ValueError):self.b.book(self.resource,'2026-12-15T10:00:00-08:00',30,0,0,'Exceeds weekly capacity')
        self.assertEqual(self.b.appointments(),[])
        self.store.set_week(self.resource,WEEK,60,2000)
        self.assertTrue(self.store.week_report(self.resource,WEEK)['over_capacity'])

    def test_week_boundary_travel_is_split_without_double_counting(self):
        self.store.set_week(self.resource,'2026-12-07',2400)
        self.a.book(self.resource,'2026-12-13T23:45:00-08:00',30,15,15,'Synthetic cross-week visit')
        previous=self.store.week_report(self.resource,'2026-12-07')
        following=self.store.week_report(self.resource,'2026-12-14')
        self.assertEqual((previous['scheduled_minutes'],following['scheduled_minutes']),(30,30))
        self.assertEqual((previous['repair_minutes'],following['repair_minutes']),(15,15))
        self.assertIsNone(previous['projected_revenue_cents'])
        self.assertEqual(following['projected_revenue_cents'],0)

    def test_custody_and_completion_need_evidence(self):
        self.a.authorize('Synthetic test repair')
        with self.assertRaises(sqlite3.IntegrityError):self.a.complete()
        with self.assertRaises(ValueError):self.a.custody('returned','2026-12-01T12:00:00Z','Cannot return unreceived device')
        self.a.custody('received','2026-12-01T12:00:00Z','Synthetic condition at intake')
        with self.assertRaises(ValueError):self.a.custody('bench_transfer','2026-11-30T12:00:00Z','Out of sequence')
        with self.assertRaises(sqlite3.IntegrityError):self.a.complete()
        for name in ('power_on','repair_function','cosmetic_check','data_handling'):
            self.a.record_check(name,'pass','Synthetic observed result, no customer data used')
        self.a.complete();self.a.custody('returned','2026-12-02T12:00:00Z','Synthetic return receipt reference')
        self.assertEqual([r['event'] for r in self.a.log()['custody']],['received','returned'])
        self.assertEqual(self.b.log()['custody'],[])
        with self.assertRaises(sqlite3.IntegrityError):self.a.record_check('power_on','not_applicable','Cannot overwrite completed evidence')
        with self.assertRaises(ValueError):self.a.book(self.resource,'2026-12-14T10:00:00-08:00',30,0,0,'Closed job')
        with self.assertRaises(sqlite3.IntegrityError):self.store._db.execute('DELETE FROM custody_events')

    def test_media_review_is_bound_to_bytes_permission_and_job(self):
        footage=Path(self.tmp.name)/'synthetic-demo.txt';footage.write_text('Synthetic footage stand-in; contains no real customer information')
        asset=self.a.register_media(footage)
        self.assertFalse(self.a.media_ready(asset))
        with self.assertRaises(AccessDenied):self.b.media_permission(asset,'Other job cannot grant permission')
        with self.assertRaises(ValueError):self.a.review_media(asset,'Checked','Checked','approved')
        self.a.media_permission(asset,'Synthetic owner-demo authorization record')
        self.a.review_media(asset,'Synthetic privacy review notes','Synthetic technical review notes','approved')
        self.assertTrue(self.a.media_ready(asset))
        footage.write_text('Changed edit')
        self.assertFalse(self.a.media_ready(asset))
        with self.assertRaises(ValueError):self.a.review_media(asset,'Old file','Old file','approved')
        footage.write_text('Synthetic footage stand-in; contains no real customer information')
        self.a.revoke_media_permission(asset);self.assertFalse(self.a.media_ready(asset))
        self.a.media_permission(asset,'New synthetic permission; prior review must not carry over')
        self.assertFalse(self.a.media_ready(asset))
        self.a.review_media(asset,'New privacy review','New technical review','approved')
        self.assertTrue(self.a.media_ready(asset))
        self.a.review_media(asset,'Unresolved issue','Needs change','rejected')
        self.assertFalse(self.a.media_ready(asset))
        footage.unlink()
        self.assertFalse(self.a.media_ready(asset))

    def test_two_connections_cannot_both_accept_conflicting_jobs(self):
        barrier=threading.Barrier(2);results=[]
        def accept(token):
            store=Operations(self.path)
            try:
                barrier.wait()
                store.job(token).book(self.resource,'2026-12-14T10:00:00-08:00',60,15,15,'Synthetic competing reservation')
                results.append('accepted')
            except sqlite3.IntegrityError:results.append('conflict')
            finally:store.close()
        threads=[threading.Thread(target=accept,args=(token,)) for token in (self.token_a,self.token_b)]
        for thread in threads:thread.start()
        for thread in threads:thread.join(timeout=15)
        self.assertEqual(sorted(results),['accepted','conflict'])
        self.assertEqual(self.store._db.execute('SELECT COUNT(*) FROM appointments').fetchone()[0],1)


    def test_device_can_have_separate_repeat_jobs(self):
        job_c,token_c=self.store.create_job('TEST-A',self.model,'synthetic-repeat-visit','test-technician')
        repeat=self.store.job(token_c)
        self.assertEqual(repeat.details()['device_id'],self.a.details()['device_id'])
        self.assertNotEqual(job_c,self.job_a)
        self.assertEqual(repeat.log()['custody'],[])
        with self.assertRaises(ValueError):
            self.store.create_job('TEST-A',self.store.register_model('Wrong synthetic model'),'bad-reference','technician')

    def test_two_connections_cannot_reserve_the_same_last_part(self):
        self.approved(self.a);self.approved(self.b)
        self.store.move_stock(self.location,101,1,'One synthetic part')
        barrier=threading.Barrier(2);results=[]
        def reserve(token):
            store=Operations(self.path)
            try:
                barrier.wait();store.job(token).reserve_stock(self.location,101,1);results.append('reserved')
            except sqlite3.IntegrityError:results.append('shortage')
            finally:store.close()
        threads=[threading.Thread(target=reserve,args=(token,)) for token in (self.token_a,self.token_b)]
        for thread in threads:thread.start()
        for thread in threads:thread.join(timeout=15)
        self.assertEqual(sorted(results),['reserved','shortage'])

if __name__=='__main__':unittest.main(verbosity=2)
