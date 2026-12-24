"""Check original font assets, explicit static HTTP routes and license files."""
import hashlib
from http.server import ThreadingHTTPServer
from pathlib import Path
import re
import threading
import unittest
from urllib.request import urlopen
from urllib.error import HTTPError

import dualsky

ROOT=Path(__file__).resolve().parents[1]
FONTS={
    'Oxanium-Variable.ttf':'ead485c7bf517197db91ef657614ac37d8007775',
    'ChakraPetch-Regular.ttf':'c1167ce445c9259e963fdf210eb069dbc4107633',
    'ChakraPetch-Medium.ttf':'2e2d8da5fe043ad8e7c8e73a9461eb0706b65c66',
    'ChakraPetch-SemiBold.ttf':'802d59875aac00ea246c5ff02e09e22e2ba78776',
    'IBMPlexMono-Regular.ttf':'0c9770d5183ba60dc4350d3e011b782a320761ae',
    'IBMPlexMono-Medium.ttf':'33c546f68b6007a45a3f10e845523abb2db25399',
}
LICENSES=[x+'-OFL.txt' for x in ('oxanium','chakrapetch','ibmplexmono')]

class FontAssetsTest(unittest.TestCase):
    def test_font_integrity_and_no_external_loader(self):
        css=(ROOT/'web/style.css').read_text(encoding='utf-8')
        self.assertEqual(set(re.findall(r"url\('/fonts/([^']+)'\)",css)),set(FONTS))
        self.assertNotIn('fonts.googleapis.com',css)
        self.assertNotIn('fonts.gstatic.com',css)
        for name,sha in FONTS.items():
            data=(ROOT/'web/fonts'/name).read_bytes()
            self.assertEqual(data[:4],b'\x00\x01\x00\x00')
            self.assertEqual(hashlib.sha1(f'blob {len(data)}\0'.encode()+data,usedforsecurity=False).hexdigest(),sha)
        for name in LICENSES:
            self.assertIn('SIL OPEN FONT LICENSE', (ROOT/'web/fonts'/name).read_text(encoding='utf-8').upper())

    def test_font_file_http_allowlist(self):
        # Static paths need no manager or SDR. Other paths must not read files.
        with ThreadingHTTPServer(('127.0.0.1',0),dualsky.make_handler(object())) as srv:
            worker=threading.Thread(target=srv.serve_forever,daemon=True)
            worker.start()
            try:
                base=f'http://127.0.0.1:{srv.server_port}'
                for name in [*FONTS,*LICENSES]:
                    with urlopen(base+'/fonts/'+name,timeout=3) as res:
                        self.assertEqual(res.headers.get_content_type(),'font/ttf' if name in FONTS else 'text/plain')
                        self.assertEqual(res.read(),(ROOT/'web/fonts'/name).read_bytes())
                for path in ('/fonts/unknown.ttf','/fonts/../config.json','/fonts/%2e%2e/../config.json'):
                    with self.assertRaises(HTTPError) as ctx:urlopen(base+path,timeout=3)
                    self.assertEqual(ctx.exception.code,404)
            finally:
                srv.shutdown()
                worker.join(3)

if __name__=='__main__':unittest.main()
