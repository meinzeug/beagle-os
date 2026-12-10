"""Android USB selection and reconnect behavior."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

PATH = Path(__file__).resolve().parents[2] / 'thin-client-assistant/runtime/beagle_android_usb_export.py'
spec = importlib.util.spec_from_file_location('android_usb_export', PATH)
export = importlib.util.module_from_spec(spec)
spec.loader.exec_module(export)


class AndroidUsbExportTests(unittest.TestCase):
    def test_only_adb_devices_without_protected_interfaces_are_selected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            device = root / '1-2.1'
            device.mkdir()
            for name, value in {'idVendor': '2717', 'idProduct': 'ff48',
                                'busnum': '1', 'devnum': '10', 'bDeviceClass': '00'}.items():
                (device / name).write_text(value)
            interface = root / '1-2.1:1.0'
            interface.mkdir()
            for name, value in {'bInterfaceClass': 'ff', 'bInterfaceSubClass': '42',
                                'bInterfaceProtocol': '01'}.items():
                (interface / name).write_text(value)
            self.assertEqual(export.candidates(root, root / 'kernel'), {'1-2.1': ('1', '10', '2717', 'ff48')})
            protected = root / '1-2.1:1.1'
            protected.mkdir()
            (protected / 'bInterfaceClass').write_text('03')
            self.assertEqual(export.candidates(root, root / 'kernel'), {})
            (protected / 'bInterfaceClass').write_text('08')
            self.assertEqual(export.candidates(root, root / 'kernel'), {})
            (protected / 'bInterfaceClass').write_text('0e')
            self.assertEqual(export.candidates(root, root / 'kernel'), {})

    def test_replug_rebinds_without_touching_unchanged_device(self):
        old = {'1-1': ('old',), '1-2': ('same',)}
        new = {'1-1': ('new',), '1-2': ('same',)}
        calls = []
        result = export.reconcile(old, new, {'1-1', '1-2'}, lambda op, bus: calls.append((op, bus)) or True)
        self.assertEqual(calls, [('unbind', '1-1'), ('bind', '1-1')])
        self.assertEqual(result, new)

    def test_busy_phone_is_retried_without_rebinding_second_phone(self):
        ready = {'1-2': ('healthy',)}
        attached = {**ready, '1-1': ('busy',)}
        attempts = []
        def bind(verb, bus):
            attempts.append((verb, bus))
            return len(attempts) > 1
        previous = export.reconcile(ready, attached, set(ready), bind)
        self.assertEqual(previous, ready)
        self.assertEqual(export.reconcile(previous, attached, set(ready), bind), attached)
        self.assertEqual(attempts, [('bind', '1-1'), ('bind', '1-1')])

    def test_failed_unbind_is_retried_without_forgetting_old_identity(self):
        old = {'1-1': ('old',)}
        calls = []
        result = export.reconcile(old, {'1-1': ('new',)}, {'1-1'}, lambda op, bus: calls.append((op, bus)) or False)
        self.assertEqual(calls, [('unbind', '1-1')])
        self.assertEqual(result, old)


if __name__ == '__main__':
    unittest.main()
