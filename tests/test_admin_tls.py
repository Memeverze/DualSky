"""Direct TLS listener test using a temporary self-signed test certificate."""
import http.client
import json
from pathlib import Path
import shutil
import ssl
import subprocess
import tempfile
import threading
import unittest
from admin_auth import Auth, listener
from appliance import DashboardHTTPServer
import dualsky

@unittest.skipUnless(shutil.which('openssl'),'OpenSSL CLI needed for test certificate only')
class TLSTest(unittest.TestCase):
    def test_authenticated_wildcard_https_and_secure_cookie(self):
        with tempfile.TemporaryDirectory() as d:
            dest=Path(d);cert=dest/'cert.pem';key=dest/'key.pem'
            subprocess.run([shutil.which('openssl'),'req','-x509','-newkey','rsa:2048','-nodes','-days','1','-subj','/CN=localhost','-addext','subjectAltName=DNS:localhost,IP:127.0.0.1','-keyout',str(key),'-out',str(cert)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            auth=Auth(d)
            cfg={'host':'0.0.0.0','port':0,'tls_cert':str(cert),'tls_key':str(key),'allowed_hosts':[]}
            self.assertEqual(listener(cfg,auth),('127.0.0.1',None))
            auth.recover('test password for tls')
            bind,tls=listener(cfg,auth);self.assertEqual(bind,'0.0.0.0')
            app=type('Fixture',(),{'cfg':{'dashboard':cfg},'demo':False})()
            with DashboardHTTPServer((bind,0),dualsky.make_handler(app,auth),tls=tls) as srv:
                th=threading.Thread(target=srv.serve_forever,daemon=True);th.start()
                try:
                    ctx=ssl.create_default_context(cafile=str(cert))
                    conn=http.client.HTTPSConnection('127.0.0.1',srv.server_port,context=ctx,timeout=5)
                    conn.request('POST','/api/auth/login',json.dumps({'role':'admin','password':'test password for tls'}),
                        {'Content-Type':'application/json','X-DualSky-Auth':'1','Origin':f'https://127.0.0.1:{srv.server_port}'})
                    res=conn.getresponse();self.assertEqual(res.status,200);self.assertIn('; Secure',res.getheader('Set-Cookie'));res.read();conn.close()
                finally:srv.shutdown();th.join(3)
