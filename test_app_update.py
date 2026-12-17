import unittest

from app_update import choose_release


def release(tag,**changes):
    return {
        "tag_name":tag,
        "published_at":"2026-12-17T07:00:00Z",
        "draft":False,
        "prerelease":"-preview." in tag,
        "assets":[{"name":f"GradeAssist-Windows-x64-{tag.removeprefix('v')}.zip",
                   "state":"uploaded","size":1000}],
    }|changes


class AppUpdateTests(unittest.TestCase):
    def test_numeric_previews_and_stable_upgrade(self):
        previews=[release("v0.7-preview.9"),release("v0.7-preview.10")]
        self.assertEqual(choose_release(previews,"0.7-preview.8"),"v0.7-preview.10")
        self.assertEqual(choose_release(previews+[release("v0.7")],"0.7-preview.10"),"v0.7")
        self.assertIsNone(choose_release(previews,"0.7"))

    def test_ignores_drafts_missing_assets_and_older_versions(self):
        releases=[
            release("v0.7-preview.2"),
            release("v0.7-preview.3"),
            release("v0.7-preview.4",draft=True),
            release("v0.7-preview.5",assets=[]),
            release("v0.7-preview.6",published_at=None),
        ]
        self.assertIsNone(choose_release(releases,"0.7-preview.3"))
        with self.assertRaises(ValueError):
            choose_release({"message":"API unavailable"})

    def test_stable_build_stays_on_stable_channel(self):
        releases=[release("v0.8.1"),release("v0.9-preview.1")]
        self.assertEqual(choose_release(releases,"0.8.0"),"v0.8.1")
