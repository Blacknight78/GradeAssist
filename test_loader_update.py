from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import live_setup as setup
import loader_update as update


class LoaderUpdateTests(unittest.TestCase):
    def setUp(self):
        self.game=Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.game/"dirttown.exe").write_bytes(b"fixture")
        self.enterContext(patch.object(setup,"PUBLIC_BUILD",sha256(b"fixture").hexdigest()))
        self.running=self.enterContext(patch.object(setup,"game_running",return_value=False))
        setup.configure(self.game,True)
        self.loader=self.game/"version.dll"
        self.previous=self.loader.read_bytes()
        self.dll=b"MZ fixture DT-MOD-LOADER-VERSION=4.0.5;"
        archive=BytesIO()
        with ZipFile(archive,"w") as zip_file:
            zip_file.writestr("version.dll",self.dll)
        self.archive=archive.getvalue()
        name="DirtTownModLoader_4.0.5.zip"
        self.release={
            "tag_name":"v4.0.5", "draft":False,"prerelease":False,
            "body":"- Same game builds as 4.0.4: public `25c710534b58`, SDK API v5.",
            "assets":[{"name":name,"browser_download_url":f"{update.ORIGIN}/v4.0.5/{name}",
                       "size":len(self.archive),"digest":"sha256:"+sha256(self.archive).hexdigest()}],
        }

    def test_selects_only_stable_releases_declaring_build_and_api(self):
        self.assertIsNotNone(update.choose_release([self.release],(4,0,1)))
        self.assertIsNone(update.choose_release([self.release],(4,0,5)))
        for change in (
            {"prerelease":True}, {"draft":True}, {"body":"Startup passed on 25c710534b58 (SDK API v5)."},
            {"body":self.release["body"].replace("v5","v6")},
            {"body":"- Public 25c710534b58 no longer supported. SDK API v5."},
            {"assets":[dict(self.release["assets"][0],browser_download_url="https://example.test/loader.zip")]},
        ):
            with self.subTest(change=change):
                self.assertIsNone(update.choose_release([self.release|change],(4,0,1)))

    def test_update_changes_only_managed_loader_and_uninstalls(self):
        options=(self.game/setup.OPTIONS).read_bytes()
        bridge=setup.plugin_path(self.game).read_bytes()
        with patch.object(update,"fetch",side_effect=[json.dumps([self.release]).encode(),self.archive]):
            self.assertIn("4.0.5",update.update_loader(self.game))
        self.assertEqual(self.loader.read_bytes(),self.dll)
        self.assertEqual((self.game/setup.OPTIONS).read_bytes(),options)
        self.assertEqual(setup.plugin_path(self.game).read_bytes(),bridge)
        setup.configure(self.game,False)
        self.assertFalse(self.loader.exists())

    def test_checksum_failure_or_open_game_preserves_previous_loader(self):
        with patch.object(update,"fetch",side_effect=[json.dumps([self.release]).encode(),b"corrupt"]):
            with self.assertRaisesRegex(setup.SetupError,"checksum"):
                update.update_loader(self.game)
        self.assertEqual(self.loader.read_bytes(),self.previous)
        self.running.return_value=True
        with patch.object(update,"fetch") as fetch:
            with self.assertRaisesRegex(setup.SetupError,"Close Dirt Town"):
                update.update_loader(self.game)
            fetch.assert_not_called()
        self.assertEqual(self.loader.read_bytes(),self.previous)
