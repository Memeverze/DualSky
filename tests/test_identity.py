"""TPainter v1.15-dev USB discovery and role-identity regression tests."""
import pathlib
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from sdr_identity import discover, parse_discovery, resolve, StartupGuard, IdentityUnavailable, validate_identity

V3={'vendor':'Realtek','product':'RTL2838UHIDIR','serial':'00000001'}
V4={'vendor':'Clone','product':'V4','serial':'00000002'}
def listing(rows):
    out=f'Found {len(rows)} device(s):\n'
    for i,d in enumerate(rows):
        out+=f"  {i}:  {d['vendor']}, {d['product']}, SN: {d['serial']}\n"
    return out+'\nNo matching devices found.\n'
def selected(idx,identity):
    return f"{idx}: {identity['vendor']}, {identity['product']}, SN: {identity['serial']} (currently selected)\r\n".encode()

class IdentityTests(unittest.TestCase):
    def test_swapped_usb_order_keeps_rx1_identity(self):
        a=parse_discovery(listing([V3,V4]))
        b=parse_discovery(listing([V4,V3]))
        self.assertEqual(resolve(a,V3),0)
        self.assertEqual(resolve(b,V3),1)
        self.assertEqual(resolve(b,V4),0)
    def test_one_device_missing_never_falls_back(self):
        d=parse_discovery(listing([V4]))
        with self.assertRaises(IdentityUnavailable) as err:resolve(d,V3)
        self.assertEqual(err.exception.state,'missing')
        self.assertEqual(resolve(d,V4),0)
    def test_unpaired_never_uses_first_device(self):
        with self.assertRaises(IdentityUnavailable) as err:resolve(parse_discovery(listing([V3,V4])),None)
        self.assertEqual(err.exception.state,'unbound')
    def test_duplicate_usb_descriptors_fail_closed(self):
        d=parse_discovery(listing([V3,V3]))
        self.assertTrue(all(x['ambiguous'] and not x['bindable'] for x in d))
        with self.assertRaises(IdentityUnavailable) as err:resolve(d,V3)
        self.assertEqual(err.exception.state,'ambiguous')
    def test_matching_serial_distinct_product_descriptors(self):
        clone={**V4,'serial':V3['serial']}
        d=parse_discovery(listing([clone,V3]))
        self.assertEqual(resolve(d,V3),1)
        self.assertEqual(resolve(d,clone),0)
    def test_no_device_empty_and_blank_serial_not_bindable(self):
        self.assertEqual(parse_discovery('No supported devices found.'),[])
        d=parse_discovery(listing([{**V3,'serial':''}]))
        self.assertFalse(d[0]['bindable'])
        with self.assertRaises(ValueError):validate_identity(d[0]['identity'])
    def test_unexpected_or_partial_listing_rejected(self):
        with self.assertRaises(RuntimeError):parse_discovery('Error loading DLL')
        with self.assertRaises(RuntimeError):parse_discovery(listing([V3]).replace('Found 1','Found 2'))
    def test_discovery_reuses_decoder_and_no_network_or_sdr_selection(self):
        fake=subprocess.CompletedProcess([],1,listing([V3,V4]).encode())
        with patch('sdr_identity.subprocess.run',return_value=fake) as run:
            devices=discover(ROOT/'decoder/dump1090.exe')
        self.assertEqual(resolve(devices,V3),0)
        argv=run.call_args.args[0]
        self.assertEqual(argv[1:3],['--quiet','--device-index'])
        self.assertTrue(argv[3].startswith('DUALSKY_DISCOVERY_'))
        self.assertNotIn('--net',argv)
    def test_startup_guard_fragmented_selected_line(self):
        guard=StartupGuard(V3,1)
        row=selected(1,V3)
        self.assertFalse(guard.feed(row[:12]))
        self.assertTrue(guard.feed(row[12:]))
    def test_startup_guard_wrong_identity_blocks_frames(self):
        guard=StartupGuard(V3,0)
        with self.assertRaises(IdentityUnavailable) as err:guard.feed(selected(0,V4))
        self.assertEqual(err.exception.state,'mismatch')
        self.assertFalse(guard.verified)
    def test_startup_guard_unplug_revokes_before_internal_reconnect(self):
        guard=StartupGuard(V3,0)
        self.assertTrue(guard.feed(selected(0,V3)))
        with self.assertRaises(IdentityUnavailable):guard.feed(b'timestamp  Warning: lost the connection to the RTLSDR device.\r\n')
        self.assertFalse(guard.verified)
    def test_startup_guard_ignores_nonselected_listing(self):
        guard=StartupGuard(V3,0)
        self.assertFalse(guard.feed(listing([V3,V4]).encode()))

    def test_actual_v3_tuner_only_log(self):
        guard=StartupGuard(V3,1)
        guard.feed(b'Found Rafael Micro R820T tuner\r\n')
        self.assertIn('R820T',guard.proof())

    def test_actual_v4_tuner_only_log(self):
        identity={'vendor':'RTLSDRBlog','product':'Blog V4','serial':'00000001'}
        guard=StartupGuard(identity,0)
        guard.feed(b'Found Rafael Micro R828D tuner\r\n')
        self.assertIsNone(guard.proof())
        guard.feed(b'RTL-SDR Blog V4 Detected\r\n')
        self.assertIn('Blog V4/R828D',guard.proof())

    def test_contradictory_tuner_rejected(self):
        identity={'vendor':'RTLSDRBlog','product':'Blog V4','serial':'00000001'}
        with self.assertRaises(IdentityUnavailable):
            StartupGuard(identity,0).feed(b'Found Rafael Micro R820T tuner\n')
        with self.assertRaises(IdentityUnavailable):
            StartupGuard(V3,1).feed(b'Found Rafael Micro R828D tuner\nRTL-SDR Blog V4 Detected\n')

if __name__=='__main__': unittest.main()
