import unittest
from unittest.mock import patch

from scripts.model_resources import check_capacity


class CapacityTest(unittest.TestCase):
    def test_comfyui_memory_pressure_stops_before_inference(self):
        with patch("scripts.model_resources.subprocess.check_output", return_value="32607,30311,1877\n"):
            with self.assertRaisesRegex(RuntimeError, "No model loaded"):
                check_capacity()

    def test_capacity_is_reported_when_sufficient(self):
        with patch("scripts.model_resources.subprocess.check_output", return_value="32607,1000,31607\n"):
            self.assertEqual(check_capacity()["free_mib"], 31607)

    def test_missing_telemetry_prevents_loading(self):
        with patch("scripts.model_resources.subprocess.check_output", side_effect=OSError("missing")):
            with self.assertRaisesRegex(RuntimeError, "no model will be loaded"):
                check_capacity()
