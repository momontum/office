"""P420 placement logic and backwards-compatible display preferences."""
from pathlib import Path
import json
import tempfile
import unittest

from desktop.app_config import ConfigStore
from desktop.window_placement import fit_window_bounds, valid_bounds


class WindowPlacementTest(unittest.TestCase):
    def test_small_scaled_screen_and_taskbar(self):
        for screen in [(0, 0, 1280, 680), (0, 0, 960, 500), (0, 0, 640, 420)]:
            x, y, w, h = fit_window_bounds([screen])
            self.assertGreaterEqual(x, screen[0])
            self.assertGreaterEqual(y, screen[1])
            self.assertLessEqual(x + w, screen[0] + screen[2])
            self.assertLessEqual(y + h, screen[1] + screen[3])
            self.assertGreater(w, 0)
            self.assertGreater(h, 0)

    def test_negative_coordinate_monitor_and_detached_screen(self):
        primary = (0, 0, 1920, 1040)
        secondary = (-1280, -100, 1280, 720)
        saved = [-1000, -80, 900, 650]
        x, y, w, h = fit_window_bounds([primary, secondary], saved)
        self.assertLess(x, 0)
        self.assertGreaterEqual(x, secondary[0])
        self.assertLessEqual(x + w, 0)
        self.assertLessEqual(y + h, secondary[1] + secondary[3])
        x, y, w, h = fit_window_bounds([primary], saved)
        self.assertGreaterEqual(x, 0)
        self.assertLessEqual(x + w, primary[2])

    def test_untrusted_or_oversized_preferences(self):
        for bad in (None, "12,34", [0, 0, -5, 800], [True, 0, 400, 400], [0, 0, 10**10, 500]):
            self.assertFalse(valid_bounds(bad))
            self.assertEqual(fit_window_bounds([(0, 0, 800, 600)], bad),
                             fit_window_bounds([(0, 0, 800, 600)]))
        self.assertEqual(fit_window_bounds([(0, 0, 800, 600)], [100, 50, 4000, 3000]),
                         (32, 32, 736, 536))

    def test_config_display_preferences_roundtrip_and_old_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"db_path": "real.sqlite3", "theme": "dark"}), encoding="utf-8")
            store = ConfigStore(str(path))
            cfg = store.load()
            self.assertIsNone(cfg.window_bounds)
            self.assertFalse(cfg.window_maximized)
            cfg.window_bounds = [-1000, 100, 900, 600]
            cfg.window_maximized = True
            store.save(cfg)
            saved = store.load()
            self.assertEqual(saved.window_bounds, cfg.window_bounds)
            self.assertTrue(saved.window_maximized)
            self.assertEqual(saved.db_path, "real.sqlite3")
            path.write_text(json.dumps({"db_path": "real.sqlite3", "window_bounds": [0, 0, 5, 5],
                                        "window_maximized": "yes"}), encoding="utf-8")
            cfg = store.load()
            self.assertEqual(cfg.db_path, "real.sqlite3")
            self.assertIsNone(cfg.window_bounds)
            self.assertFalse(cfg.window_maximized)


if __name__ == "__main__":
    unittest.main()
