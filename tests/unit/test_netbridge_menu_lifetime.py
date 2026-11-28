from __future__ import annotations

import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PyQt5 import QtCore, QtWidgets
except ImportError:
    QtCore = QtWidgets = None

ROOT = Path(__file__).resolve().parents[2]
TRAY = ROOT / "beagle-host/netbridge/beagle-netbridge-tray"
TEMPLATE = ROOT / "beagle-host/templates/ubuntu-beagle/firstboot-provision.sh.tpl"


def load_clear_menu(source: str):
    namespace = {"__name__": "netbridge_tray_test", "__file__": str(TRAY)}
    exec(compile(source, str(TRAY), "exec"), namespace)
    return namespace["clear_menu"]


@unittest.skipIf(QtWidgets is None, "PyQt5 is required for the menu lifetime test")
class MenuLifetimeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_repeated_refresh_releases_submenus(self):
        template = TEMPLATE.read_text(encoding="utf-8")
        embedded = template.split("<<'NETBRIDGETRAYEOF'\n", 1)[1].split("\nNETBRIDGETRAYEOF", 1)[0]
        for label, source in (("standalone", TRAY.read_text(encoding="utf-8")), ("firstboot", embedded)):
            with self.subTest(source=label):
                clear_menu = load_clear_menu(source)
                menu = QtWidgets.QMenu()
                for _ in range(100):
                    submenu = menu.addMenu("Parent")
                    submenu.addMenu("Child").addAction("Entry")
                    clear_menu(menu)
                    QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
                    self.assertEqual(menu.findChildren(QtWidgets.QMenu), [])
                hits = []
                menu.addMenu("New").addAction("Action", lambda: hits.append(True)).trigger()
                self.assertEqual(hits, [True])
                menu.deleteLater()
                QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)


if __name__ == "__main__":
    unittest.main()
