from pathlib import Path
import tempfile
import unittest
from appliance import paths_from_service_argv,runtime_paths

class RuntimePaths(unittest.TestCase):
    def test_service_canonical_paths_only_for_matching_installation(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'app';data=Path(d)/'receiver data';config=data/'service-config.json'
            argv=[str(root/'python/python.exe'),'-u',str(root/'service_host.py'),'--config',str(config),'--data-dir',str(data)]
            matched=paths_from_service_argv(root,argv);self.assertEqual(matched,(config.resolve(),data.resolve()))
            self.assertIsNone(paths_from_service_argv(root,argv+['--demo']))
            self.assertIsNone(paths_from_service_argv(Path(d)/'another',argv))
            self.assertIsNone(paths_from_service_argv(root,[*argv[:4],str(root/'config.json'),*argv[5:]]))
            lookup=lambda r:matched
            self.assertEqual(runtime_paths(root,lookup=lookup),matched)
            self.assertEqual(runtime_paths(root,config=config,lookup=lookup),matched)
            self.assertEqual(runtime_paths(root,data=data,lookup=lookup),matched)
            self.assertEqual(runtime_paths(root,config=root/'config.json',lookup=lookup),((root/'config.json').resolve(),(root/'data').resolve()))
            self.assertEqual(runtime_paths(root,demo=True,lookup=lookup),((root/'config.json').resolve(),(root/'demo-data').resolve()))
