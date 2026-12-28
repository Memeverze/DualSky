import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from release_update import version,candidate,stage_asset,REPO

def rel(tag,payload=b'installer',prerelease=True,digest=True):
    version=tag[1:];core,_,stage=version.partition('-')
    name='DualSky-'+core+('-'+stage.title() if stage else '')+'-Setup-x64.exe'
    return {'tag_name':tag,'draft':False,'prerelease':prerelease,'assets':[{'name':name,'size':len(payload),'digest':'sha256:'+hashlib.sha256(payload).hexdigest() if digest else None,
                    'browser_download_url':f'https://github.com/{REPO}/releases/download/{tag}/{name}'}], 'body':'notes'}
class Opener:
    def __init__(self,data):self.data=data
    def open(self,req,timeout):return io.BytesIO(self.data)

class UpdateTest(unittest.TestCase):
    def test_numeric_precedence(self):
        self.assertGreater(version('1.4.4-alpha.10'),version('1.4.4-alpha.2'))
        self.assertGreater(version('1.4.4-alpha.1'),version('1.4.3.1-prototype'))
        self.assertGreater(version('1.4.4'),version('1.4.4-rc.9'))
        self.assertIsNone(version('arbitrary'))
    def test_channels_and_assets(self):
        rs=[rel('v1.4.4-alpha.2'),rel('v1.4.4-alpha.1'), rel('v1.4.3.1-prototype')]
        self.assertIsNone(candidate(rs,'1.4.3.1-prototype','stable'))
        self.assertEqual(candidate(rs,'1.4.3.1-prototype','prototype')['tag'],'v1.4.4-alpha.2')
        self.assertIsNone(candidate(rs,'1.4.4-alpha.2','prototype'))
        rs.append(rel('v1.4.4',prerelease=False))
        self.assertEqual(candidate(rs,'1.4.4-alpha.2','stable')['tag'],'v1.4.4')
        rs[-1]['assets'][0]['browser_download_url']='https://untrusted.example/installer.exe'
        self.assertIsNone(candidate(rs,'1.4.4-alpha.2','stable'))
    def test_verified_stage_and_corruption(self):
        with tempfile.TemporaryDirectory() as d:
            asset=candidate([rel('v1.4.4-alpha.2')],'1.4.4-alpha.1','prototype')
            with self.assertRaises(OSError):stage_asset(asset,d,Opener(b'corrupted'))
            self.assertEqual(list(Path(d).iterdir()),[])
            path=stage_asset(asset,d,Opener(b'installer'));self.assertEqual(path.read_bytes(),b'installer')
            with self.assertRaises(ValueError):stage_asset({**asset,'sha256':None},d,Opener(b'installer'))
            with self.assertRaises(ValueError):stage_asset({**asset,'url':'https://evil.example/s.exe'},d,Opener(b'installer'))
    def test_transaction_asset_exact_name_and_pin_gate(self):
        r=rel('v1.4.4-alpha.2')
        normal=r['assets'][0]
        update={**normal,'name':normal['name'].replace('-Setup-','-Update-'),
                'browser_download_url':normal['browser_download_url'].replace('-Setup-','-Update-')}
        r['assets'].append(update)
        c=candidate([r],'1.4.4-alpha.1','prototype')
        self.assertEqual(c['transaction_asset']['name'],update['name'])
        with tempfile.TemporaryDirectory() as d:
            path=stage_asset(c['transaction_asset'],d,Opener(b'installer'))
            self.assertEqual(path.name,update['name'])
            with self.assertRaises(ValueError):
                stage_asset({**c['transaction_asset'],'name':'DualSky-1.4.3-Update-x64.exe',
                             'url':'https://github.com/Memeverze/DualSky/releases/download/v1.4.4-alpha.2/DualSky-1.4.3-Update-x64.exe'},d,Opener(b'installer'))
        update['browser_download_url']='https://evil.example/update.exe'
        self.assertIsNone(candidate([r],'1.4.4-alpha.1','prototype')['transaction_asset'])
    def test_no_digest_no_execution(self):
        asset=candidate([rel('v1.4.4-alpha.2',digest=False)],'1.4.4-alpha.1','prototype')
        self.assertIsNone(asset['sha256'])

if __name__=='__main__':unittest.main()
