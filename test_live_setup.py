import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import live_setup as setup


class LiveSetupTests(unittest.TestCase):
    def setUp(self):
        self.game=Path(self.enterContext(tempfile.TemporaryDirectory()))
        executable=self.game/"dirttown.exe"
        executable.write_bytes(b"fixture")
        self.enterContext(patch.object(setup,"PUBLIC_BUILD",sha256(b"fixture").hexdigest()))
        self.running=self.enterContext(patch.object(setup,"game_running",return_value=False))
        self.options=self.game/setup.OPTIONS

    def test_enable_and_disable_restore_only_managed_files(self):
        self.options.parent.mkdir()
        self.options.write_bytes(b"spawner = false\r\nextended luau = false\r\n")
        setup.configure(self.game,True)
        self.assertIn(b"extended luau = true",self.options.read_bytes())
        self.assertTrue(setup.plugin_path(self.game).is_file())
        setup.configure(self.game,True)
        self.options.write_bytes(self.options.read_bytes()+b"# Changed later\r\n")
        setup.configure(self.game,False)
        self.assertEqual(self.options.read_bytes(),b"spawner = false\r\nextended luau = false\r\n# Changed later\r\n")
        self.assertFalse((self.game/"version.dll").exists())
        self.assertFalse(setup.plugin_path(self.game).exists())
        self.assertFalse((self.game/setup.MARKER).exists())

    def test_preserve_existing_loader_and_reject_running_or_unsupported_game(self):
        loader=self.game/"version.dll"
        loader.write_bytes(b"some other loader")
        with self.assertRaisesRegex(setup.SetupError,"existing setup"):
            setup.configure(self.game,True)
        self.assertEqual(loader.read_bytes(),b"some other loader")
        self.assertFalse(self.options.exists())
        (self.game/"dirttown.exe").write_bytes(b"other game version")
        with self.assertRaisesRegex(setup.SetupError,"27366926"):
            setup.configure(self.game,True)
        self.running.return_value=True
        with self.assertRaisesRegex(setup.SetupError,"Close this copy"):
            setup.configure(self.game,True)

    def test_update_bridge_preserves_loader_and_uninstall(self):
        setup.configure(self.game,True)
        loader=self.game/"version.dll"
        original_loader=loader.read_bytes()
        newer={path:data+b"\n" for path,data in setup.bridge_assets().items()}
        with patch.object(setup,"bridge_assets",return_value=newer):
            self.assertTrue(setup.bridge_update_available(self.game))
            setup.configure(self.game,True)
            self.assertFalse(setup.bridge_update_available(self.game))
        self.assertEqual(loader.read_bytes(),original_loader)
        setup.configure(self.game,False)
        self.assertFalse(setup.plugin_path(self.game).exists())
        self.assertFalse(loader.exists())
