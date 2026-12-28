import copy
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from admin_auth import Auth, RateLimited, listener, valid_host, trusted_client, SESSION_SECONDS, IDLE_SECONDS
from appliance import DashboardHTTPServer, instance_guard, snapshot_config, restore_config
import dualsky

ROOT=Path(__file__).resolve().parents[1]
PASSWORD='correct horse battery okay'
class Fixture:
    demo=False
    cfg=json.loads((ROOT/'config.json').read_text())
    def snapshot(self):
        return dict(version='test',ts=1,uptime=3,demo=False,
              site={'name':'fixture','latitude':50.1,'longitude':10.1},receivers=[{'device_identity':{'serial':'private'},'error':'private-path'}],
              aircraft=[{'hex':'aa0001','lat':50.2,'lon':10.2,'bearing':120,'registry':{'registration':'PRIVATE_TEST'},'correlated_ranges_nm':[12.3,None],'correlated_sources':['adsb.fi ADS-B',None]}],comparison={},merge={},outputs=[{'host':'10.0.0.1','clients':[{'ip':'10.0.0.2'}]}],
              config={'secret':'private'}, discovery={'serial':'private'})
    def reset_coverage(self):self.reset=True

class AuthTest(unittest.TestCase):
    def test_setup_persistence_and_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            a=Auth(d)
            self.assertFalse(a.ready)
            self.assertFalse(a.setup('bad-code',PASSWORD,'local'))
            self.assertTrue(a.setup(a.setup_code,PASSWORD,'local'))
            self.assertFalse(a.setup('whatever',PASSWORD,'local'))
            token=a.rotate_metrics()
            self.assertNotIn(PASSWORD, a.path.read_text())
            self.assertNotIn(token,a.path.read_text())
            b=Auth(d)
            self.assertTrue(b.ready);self.assertTrue(b.metric_allowed('Bearer '+token))
            self.assertTrue(b.login('admin',PASSWORD,'local',True))
            b.recover('replacement password 123')
            self.assertFalse(b.metric_allowed('Bearer '+token))
            self.assertIsNone(b.login('admin',PASSWORD,'local',True))
    def test_password_minimum_all_account_paths(self):
        with tempfile.TemporaryDirectory() as d:
            a=Auth(d)
            with self.assertRaisesRegex(ValueError, '4–256'):
                a.setup(a.setup_code,'abc','setup')
            self.assertTrue(a.setup(a.setup_code,'aBc1','setup'))
            self.assertTrue(a.login('admin','aBc1','admin-login',True))
            self.assertTrue(a.verify_admin('aBc1','admin-verify'))
            self.assertIsNone(a.login('admin','abc','admin-login',True))
            for role in ('admin','viewer'):
                with self.assertRaises(ValueError):a.set_account(role,'abc')
                with self.assertRaises(ValueError):a.set_account(role,'x'*257)
                a.set_account(role,'z9!Q')
                self.assertTrue(a.login(role,'z9!Q',role+'-changed',True))
            b=Auth(d)
            self.assertTrue(b.login('viewer','z9!Q','viewer-reload',True))
            with self.assertRaises(ValueError):b.recover('abc')
            b.recover('r4!X')
            self.assertTrue(b.login('admin','r4!X','recovery',True))
            self.assertNotIn('viewer',b.credentials)
            b.set_account('viewer','x'*256)
            self.assertTrue(b.login('viewer','x'*256,'max-length',True))
    def test_corrupt_store_and_listener_fails_closed(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'admin-auth.json';p.write_text('{}')
            a=Auth(d)
            self.assertTrue(a.error);self.assertFalse(a.ready)
            self.assertEqual(listener({'host':'0.0.0.0','tls_cert':'x'},a),('127.0.0.1',None))
    def test_sessions_expire_and_revoke(self):
        with tempfile.TemporaryDirectory() as d:
            t=[1];a=Auth(d,clock=lambda:t[0]);a.recover(PASSWORD)
            token=a.login('admin',PASSWORD,'local',False)
            cookie='dualsky_session='+token
            self.assertTrue(a.session(cookie,False));self.assertIsNone(a.session(cookie,True))
            t[0]+=IDLE_SECONDS+1;self.assertIsNone(a.session(cookie,False))
            token=a.login('admin',PASSWORD,'local',True)
            a.set_account('admin','new password 123456')
            self.assertIsNone(a.session('dualsky_session='+token,True))
    def test_bounded_auth_attempts(self):
        with tempfile.TemporaryDirectory() as d:
            a=Auth(d)
            for i in range(6):self.assertFalse(a.setup('bad',PASSWORD,'one'))
            with self.assertRaises(RateLimited):a.setup('bad',PASSWORD,'one')
    def test_hosts_and_clients(self):
        self.assertTrue(valid_host('192.168.1.4:8099','192.168.1.4',8099,True))
        self.assertTrue(valid_host('receiver.example:8099','192.168.1.4',8099,True,['receiver.example']))
        for h in ('evil.example:8099','192.168.1.5:8099','localhost:8099','192.168.1.4:9999','192.168.1.4:8099@evil.example','192.168.1.4:8099/'):
            self.assertFalse(valid_host(h,'192.168.1.4',8099,True))
        self.assertTrue(trusted_client('10.0.0.1'));self.assertFalse(trusted_client('8.8.8.8'))
    def test_guard_snapshot(self):
        with tempfile.TemporaryDirectory() as d:
            with instance_guard(d):
                with self.assertRaises(RuntimeError):
                    with instance_guard(d):pass
            cfg={'value':1};u=Path(d)/'config.json';u.write_text(json.dumps(cfg))
            snapshot=snapshot_config(d,cfg)
            u.write_text('{"value":2}')
            restore_config(d,u,snapshot.name,lambda x:x)
            self.assertEqual(json.loads(u.read_text()),cfg)
            with self.assertRaises(ValueError):restore_config(d,u,'../config.json',lambda x:x)

class HTTPAuthTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.auth=Auth(self.tmp.name)
        self.app=Fixture()
        self.srv=DashboardHTTPServer(('127.0.0.1',0),dualsky.make_handler(self.app,self.auth))
        self.port=self.srv.server_port
        self.worker=threading.Thread(target=self.srv.serve_forever,daemon=True);self.worker.start()
    def tearDown(self):
        self.srv.shutdown();self.srv.server_close();self.worker.join(3);self.tmp.cleanup()
    def req(self,path,body=None,headers=None):
        headers=headers or {}
        conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=4)
        try:
            if body is not None:
                headers={'Content-Type':'application/json','Origin':f'http://127.0.0.1:{self.port}',**headers}
                conn.request('POST',path,json.dumps(body),headers)
            else:conn.request('GET',path,headers=headers)
            res=conn.getresponse();raw=res.read();doc=json.loads(raw) if res.headers.get_content_type()=='application/json' else raw
            return res.status,doc,res.getheader('Set-Cookie')
        finally:conn.close()
    def login(self,role='admin'):
        code,_,cookie=self.req('/api/auth/login',{'role':role,'password':PASSWORD},{'X-DualSky-Auth':'1'})
        self.assertEqual(code,200)
        self.assertIn('HttpOnly',cookie);self.assertIn('SameSite=Strict',cookie)
        headers={'Cookie':cookie.split(';')[0]}
        code,status,_=self.req('/api/auth/status',headers=headers);self.assertEqual(status['role'],role)
        headers['X-DualSky-Token']=status['csrf']
        return headers
    def test_setup_auth_csrf_and_logout(self):
        for path in ('/api/state','/api/log','/api/health','/api/history.csv','/metrics'):
            self.assertEqual(self.req(path)[0],401)
        self.assertEqual(self.req('/api/reset-coverage',{})[0],403)
        self.assertEqual(self.req('/api/auth/setup',{'code':self.auth.setup_code,'password':PASSWORD},{'X-DualSky-Auth':'1','Origin':'http://evil.example'})[0],403)
        self.assertEqual(self.req('/api/auth/setup',{'code':self.auth.setup_code,'password':PASSWORD},{'X-DualSky-Auth':'1'})[0],200)
        headers=self.login()
        code,snap,_=self.req('/api/state',headers=headers);self.assertEqual(code,200);self.assertTrue(snap['can_control'])
        self.assertEqual(self.req('/api/reset-coverage',{}, {'Cookie':headers['Cookie']})[0],403)
        self.assertEqual(self.req('/api/reset-coverage',{}, {**headers,'Origin':'http://evil.example'})[0],403)
        self.assertEqual(self.req('/api/reset-coverage',{},headers)[0],200)
        self.assertTrue(self.app.reset)
        self.assertEqual(self.req('/api/auth/logout',{},headers)[0],200)
        self.assertEqual(self.req('/api/state',headers=headers)[0],401)
    def test_viewer_and_monitoring_scope(self):
        self.auth.recover(PASSWORD);self.auth.set_account('viewer',PASSWORD)
        viewer=self.login('viewer');code,snap,_=self.req('/api/state',headers=viewer)
        self.assertIsNone(snap['site']['latitude']);self.assertIsNone(snap['site']['longitude'])
        self.assertIsNone(snap['aircraft'][0]['lat']);self.assertIsNone(snap['aircraft'][0]['lon'])
        self.assertEqual(snap['aircraft'][0]['registry'],{});self.assertEqual(snap['aircraft'][0]['correlated_ranges_nm'],[None,None])
        self.assertEqual(code,200);self.assertFalse(snap['can_control']);self.assertNotIn('control_token',snap)
        self.assertNotIn('private',json.dumps(snap));self.assertIn('hidden',json.dumps(snap))
        for path in ('/api/log','/api/history.csv','/api/aircraft.csv','/api/feeder','/api/rf-lab'):
            self.assertEqual(self.req(path,headers=viewer)[0],403)
        self.assertEqual(self.req('/api/reset-coverage',{},viewer)[0],403)
        self.assertEqual(self.req('/api/auth/metrics',{},viewer)[0],403)
        admin=self.login()
        code,doc,_=self.req('/api/auth/metrics',{},admin);self.assertEqual(code,200)
        with patch('dualsky.exposition',return_value='test_metric 1\n'):
            self.assertEqual(self.req('/metrics',headers={'Authorization':'Bearer '+doc['token']})[0],200)
            self.assertEqual(self.req('/api/state',headers={'Authorization':'Bearer '+doc['token']})[0],401)
    def test_host_and_proxy_rejection(self):
        self.assertEqual(self.req('/',headers={'Host':'evil.example:'+str(self.port)})[0],403)
        self.assertEqual(self.req('/',headers={'X-Forwarded-For':'10.0.0.5'})[0],403)

if __name__=='__main__':unittest.main()
