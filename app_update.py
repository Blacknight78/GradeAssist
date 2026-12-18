"""Find newer Windows builds published for the Grade Assist app."""
import json
import re

from loader_update import fetch


VERSION="0.7-preview.4"
REPOSITORY="Blacknight78/GradeAssist"
RELEASES=f"https://api.github.com/repos/{REPOSITORY}/releases?per_page=30"
PAGE=f"https://github.com/{REPOSITORY}/releases/tag/"
TAG=re.compile(r"v?(\d+)\.(\d+)(?:\.(\d+))?(?:-preview\.(\d+))?")


def version_key(tag):
    match=TAG.fullmatch(tag)
    if not match:
        return None
    major,minor,patch,preview=match.groups()
    return int(major),int(minor),int(patch or 0),preview is None,int(preview or 0)


def choose_release(releases,current=VERSION):
    if not isinstance(releases,list):
        raise ValueError("GitHub did not return a release list")
    installed=version_key(current)
    candidates=[]
    for release in releases:
        tag=release.get("tag_name") or ""
        key=version_key(tag)
        if (key is None or key<=installed or release.get("draft")
                or not release.get("published_at")
                or (installed[3] and (not key[3] or release.get("prerelease")))):
            continue
        assets={f"GradeAssist-Windows-x64-{tag.removeprefix('v')}.zip","GradeAssist-Windows-x64.zip"}
        if any(asset.get("name") in assets and asset.get("state")=="uploaded" and asset.get("size",0)>0
               for asset in release.get("assets",[])):
            candidates.append((key,tag))
    if candidates:
        return max(candidates)[1]
    return None


def check():
    return choose_release(json.loads(fetch(RELEASES,2*1024*1024)))
