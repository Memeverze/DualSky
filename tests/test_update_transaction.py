from pathlib import Path
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from appliance import instance_guard
from update_transaction import (
    apply_payload, build_payload, rollback, fingerprint, installed_version,
    read_package, managed, MARKER, JOURNAL, verify_publisher
)

class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        t=Path(self.tmp.name).resolve()
        self.root=t/'program';self.root.mkdir()
        self.data=self.root/'data';self.data.mkdir()
        self.tx=t/'private-backup';self.tx.mkdir()
        stage=t/'stage';stage.mkdir();self.payload=t/'payload'
        self.cfg=self.root/'config.json';self.cfg.write_text('{"receiver":"keep"}')
        (self.root/'aircraft_registry.csv').write_text('keep registry')
        (self.root/'dualsky.py').write_text('VERSION = "1.4.4-alpha.1"\n')
        (self.root/'decoder').mkdir()
        (self.root/'decoder/rtlsdr.dll').write_bytes(b'custom driver')
        (self.root/'decoder/dump1090.exe').write_bytes(b'custom decoder')
        (self.root/'web').mkdir();(self.root/'web/index.html').write_text('old')
        (self.root/'python').mkdir();(self.root/'python/python.exe').write_bytes(b'old runtime')
        (self.data/'history.sqlite3').write_bytes(b'old history')
        (self.data/'admin-auth.json').write_bytes(b'private auth fixture')
        (self.data/'capture').mkdir();(self.data/'capture/x.dsc.gz').write_bytes(b'old capture')
        for d in ('web','python','decoder'):(stage/d).mkdir()
        (stage/'dualsky.py').write_text('VERSION = "1.4.4-alpha.2"\n')
        (stage/'web/index.html').write_text('new')
        (stage/'web/new.js').write_text('new script')
        (stage/'python/python.exe').write_bytes(b'new runtime')
        (stage/'decoder/dump1090-dualsky.exe').write_bytes(b'new decoder')
        (stage/'decoder/rtlsdr.dll').write_bytes(b'do not replace')
        (stage/'config.json').write_text('invalid to deploy')
        (stage/'aircraft_registry.csv').write_text('invalid to deploy')
        build_payload(stage,self.payload,'1.4.4-alpha.2')
    def tearDown(self):self.tmp.cleanup()
    def apply(self,probe=lambda *args:None):
        return apply_payload(self.root,self.data,self.cfg,self.tx,self.payload,'v1.4.4-alpha.2',probe)
    def preserved(self):
        self.assertEqual(self.cfg.read_text(),'{"receiver":"keep"}')
        self.assertEqual((self.root/'decoder/rtlsdr.dll').read_bytes(),b'custom driver')
        self.assertEqual((self.root/'decoder/dump1090.exe').read_bytes(),b'custom decoder')
        self.assertEqual((self.root/'aircraft_registry.csv').read_text(),'keep registry')
        self.assertEqual((self.data/'history.sqlite3').read_bytes(),b'old history')
        self.assertEqual((self.data/'capture/x.dsc.gz').read_bytes(),b'old capture')
        self.assertEqual((self.data/'admin-auth.json').read_bytes(),b'private auth fixture')
    def test_commit_and_manual_rollback(self):
        doc=self.apply()
        self.assertEqual(doc['state'],'committed')
        self.assertEqual(installed_version(self.root),'1.4.4-alpha.2')
        self.preserved()
        self.assertEqual((self.tx/'original-data/capture/x.dsc.gz').read_bytes(),b'old capture')
        self.assertEqual((self.tx/'original-install/config.json').read_text(),self.cfg.read_text())
        self.assertFalse((self.data/MARKER).exists())
        rollback(self.root,self.data,self.tx)
        self.assertEqual(installed_version(self.root),'1.4.4-alpha.1')
        self.assertFalse((self.root/'web/new.js').exists())
        self.assertFalse((self.root/'decoder/dump1090-dualsky.exe').exists())
        self.preserved()
        self.assertEqual(json.loads((self.tx/JOURNAL).read_text())['state'],'rolled_back')
    def test_bad_probe_restores_program(self):
        def fail(*args):raise RuntimeError('probe failed')
        with self.assertRaisesRegex(RuntimeError,'probe failed'):self.apply(fail)
        self.assertEqual(installed_version(self.root),'1.4.4-alpha.1')
        self.assertFalse((self.data/MARKER).exists())
        self.assertEqual((self.root/'web/index.html').read_text(),'old')
        self.assertFalse((self.root/'web/new.js').exists())
        self.preserved()
    def test_mid_copy_failure_and_resume(self):
        from update_transaction import copy_atomic
        calls=[0]
        def fail(src,dst):
            calls[0]+=1
            if calls[0]==3:raise OSError('simulated disk error')
            return copy_atomic(src,dst)
        with patch('update_transaction.copy_atomic',side_effect=fail):
            with self.assertRaisesRegex(OSError,'simulated disk error'):self.apply()
        self.assertEqual(json.loads((self.tx/JOURNAL).read_text())['state'],'rolled_back')
        self.assertEqual(installed_version(self.root),'1.4.4-alpha.1')
        self.preserved()
    def test_interrupted_rollback_marker(self):
        self.apply()
        doc=json.loads((self.tx/JOURNAL).read_text())
        doc['state']='applying';(self.tx/JOURNAL).write_text(json.dumps(doc))
        (self.data/MARKER).write_text(json.dumps({'transaction':str(self.tx)}))
        with self.assertRaisesRegex(RuntimeError,'Interrupted update'):
            with instance_guard(self.data):pass
        rollback(self.root,self.data,self.tx)
        self.assertFalse((self.data/MARKER).exists())
        self.assertEqual(installed_version(self.root),'1.4.4-alpha.1')
    def test_new_capture_blocks_late_rollback(self):
        self.apply()
        fresh=self.data/'capture/new.dsc.gz';fresh.write_bytes(b'new data')
        with self.assertRaisesRegex(RuntimeError,'Receiver data changed'):rollback(self.root,self.data,self.tx)
        self.assertEqual(fresh.read_bytes(),b'new data')
        self.assertEqual(installed_version(self.root),'1.4.4-alpha.2')
    def test_corrupt_backup_blocks_rollback_before_change(self):
        self.apply()
        (self.tx/'original-install/web/index.html').write_text('damaged')
        with self.assertRaisesRegex(RuntimeError,'corrupted'):rollback(self.root,self.data,self.tx)
        self.assertEqual(installed_version(self.root),'1.4.4-alpha.2')
    def test_manifest_path_and_integrity_checks(self):
        for path in ('../config.json','web/../config.json','web//x','C:/hello','web/CON.txt','web/a:stream'):
            with self.assertRaises(ValueError):managed(path)
        self.assertIsNone(managed('config.json'))
        self.assertIsNone(managed('decoder/dump1090.exe'))
        self.assertFalse((self.payload/'config.json').exists())
        (self.payload/'web/index.html').write_text('tampered')
        with self.assertRaisesRegex(ValueError,'integrity'):self.apply()
        self.assertFalse((self.tx/JOURNAL).exists())
        self.assertEqual(installed_version(self.root),'1.4.4-alpha.1')
    def test_reject_downgrade_and_running_instance(self):
        with self.assertRaisesRegex(ValueError,'downgrade'):
            apply_payload(self.root,self.data,self.cfg,self.tx,self.payload,'1.4.4-alpha.1',lambda *a:None)
        with instance_guard(self.data):
            with self.assertRaisesRegex(RuntimeError,'Another DualSky'):self.apply()
        self.assertFalse((self.tx/JOURNAL).exists())
    def test_reject_insufficient_disk(self):
        with patch('update_transaction.shutil.disk_usage',return_value=type('Disk',(),{'free':0})()):
            with self.assertRaisesRegex(OSError,'Insufficient'):self.apply()
        self.assertFalse((self.tx/JOURNAL).exists())
    def test_refuse_external_change_to_program_before_rollback(self):
        self.apply()
        (self.root/'web/index.html').write_text('locally modified')
        with self.assertRaisesRegex(RuntimeError,'changed since'):rollback(self.root,self.data,self.tx)
        self.assertEqual((self.root/'web/index.html').read_text(),'locally modified')
    def test_unsigned_platform_gate(self):
        if os.name!='nt':
            with self.assertRaisesRegex(RuntimeError,'Authenticode'):verify_publisher(self.payload/'dualsky.py','0'*64)

if __name__=='__main__':unittest.main()
