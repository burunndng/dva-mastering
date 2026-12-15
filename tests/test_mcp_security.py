import os
import unittest
from unittest.mock import patch

import app


class MCPPrivacyTests(unittest.TestCase):
    def test_staged_path_cannot_be_read_by_unauthenticated_tool(self):
        with patch.dict(os.environ, {"DVA_PREMASTER": "/private/track.wav"}), \
             patch.object(app, "analyze_demo", return_value={"report": "demo"}) as demo, \
             patch.object(app.subprocess, "run") as run:
            self.assertEqual(app.analyze_premaster(), {"report": "demo"})
            demo.assert_called_once()
            run.assert_not_called()

    def test_demo_output_is_explicitly_labeled(self):
        result = app.analyze_demo()
        self.assertIn("Synthetic stereo demo", result["report"])


if __name__ == "__main__":
    unittest.main()
