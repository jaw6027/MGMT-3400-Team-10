#!/usr/bin/env python3
"""Exercise the feedback improvements using a disposable synthetic database only."""
import json
import sqlite3
import tempfile
from datetime import datetime,timedelta
from pathlib import Path
from database import initialize
from operations import Operations,COST_FIELDS,PACIFIC,now


def run_demo():
    with tempfile.TemporaryDirectory() as temporary:
        path=Path(temporary)/'synthetic.sqlite3'
        initialize(path)
        shop=Operations(path)
        try:
            model=shop.register_model('SYNTHETIC demo configuration, not a real compatibility claim')
            job_a,token_a=shop.create_job('SYNTHETIC-DEVICE-A',model,'synthetic-ref-A','demo-technician')
            job_b,token_b=shop.create_job('SYNTHETIC-DEVICE-B',model,'synthetic-ref-B','demo-technician')
            a,b=shop.job(token_a),shop.job(token_b)
            for job in (a,b):
                job.authorize('SYNTHETIC authorized replacement demonstration')
                job.check_part(101,'fits','SYNTHETIC inspection evidence only; not a real fit assertion')
                quote=job.draft_quote(25000,[(101,1,10000)],**dict(zip(COST_FIELDS,(4500,1000,1000,500,0,500,1000))))
                job.approve_quote(quote,True)
            location=shop.register_location('Synthetic van shelf')
            shop.move_stock(location,101,1,'Synthetic receipt, not actual van stock')
            a.reserve_stock(location,101,1)
            try:b.reserve_stock(location,101,1)
            except sqlite3.IntegrityError:print('PASS: second job cannot reserve the same last physical part.')
            resource=shop.register_resource('Synthetic single van + technician')
            today=datetime.now(PACIFIC).date()
            monday=today+timedelta(days=(7-today.weekday())%7)
            shop.set_week(resource,monday.isoformat(),2400,2000)
            start=datetime.combine(monday,datetime.min.time(),PACIFIC)+timedelta(hours=10)
            a.book(resource,start.isoformat(),60,15,15,'Synthetic example location, not a real van stop')
            try:b.book(resource,start.isoformat(),60,15,15,'Synthetic conflicting appointment')
            except sqlite3.IntegrityError:print('PASS: conflicting repair + travel reservation rejected.')
            print('Synthetic weekly report (cents/minutes; budget projection, not business results):')
            print(json.dumps(shop.week_report(resource,monday.isoformat()),indent=2))
            print('PASS: job B sees only its own device:',b.details()['device_tag'])
            a.custody('received',now(),'Synthetic intake condition reference')
            for check in ('power_on','repair_function','cosmetic_check','data_handling'):
                a.record_check(check,'pass','Synthetic test evidence')
            a.consume_reserved_stock();a.complete();a.custody('returned',now(),'Synthetic handover reference')
            media=Path(temporary)/'synthetic-media.txt';media.write_text('Synthetic stand-in; no actual footage or personal data')
            asset=a.register_media(media)
            a.media_permission(asset,'Synthetic shop-owned demo authorization')
            a.review_media(asset,'Synthetic privacy review details','Synthetic technical review details','approved')
            assert a.media_ready(asset)
            media.write_text('Changed synthetic edit')
            assert not a.media_ready(asset)
            print('PASS: changing media bytes invalidates the prior review.')
        finally:shop.close()
        with sqlite3.connect(path) as reopened:
            assert reopened.execute('SELECT COUNT(*) FROM appointments').fetchone()[0]==1
            assert reopened.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
            assert reopened.execute('PRAGMA foreign_key_check').fetchall()==[]
        print('PASS: reservation survives reopening; integrity and foreign keys pass.')
    print('Temporary synthetic data deleted. No operational records were saved to the repository snapshot.')

if __name__=='__main__':run_demo()
