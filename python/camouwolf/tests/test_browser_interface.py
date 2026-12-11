"""`camouwolf sync` keeps builds that need a newer package out of the installable list.

Which interface a browser declares, and where the launcher consults it, is
camoucore's: python/core/tests/test_browser_interface.py.
"""

import json

import requests

from camoucore.camouwolf import pkgman
from camoucore.camouwolf.__version__ import CONSTRAINTS

NEWER = CONSTRAINTS.INTERFACE + 1


def _release(tag, build, manifest, served):
    url = f"https://example.invalid/{tag}/manifest.json"
    served[url] = manifest
    return {"tag_name": tag, "prerelease": False, "assets": [
        {"name": f"camouwolf-156.0.1-{build}-lin.x86_64.zip",
         "browser_download_url": f"https://example.invalid/{tag}/browser.zip"},
        {"name": "manifest.json", "id": tag, "browser_download_url": url},
    ]}


def test_sync_keeps_builds_needing_an_upgrade_out_of_the_installable_list(monkeypatch, tmp_path, capsys):
    from camoucore.camouwolf import __main__ as cli

    served = {}

    class Response:
        def __init__(self, body):
            self.body = body

        def raise_for_status(self):
            pass

        def json(self):
            return self.body

    monkeypatch.setattr(requests, "get", lambda url, **_kwargs: Response(served[url]))
    monkeypatch.setattr(pkgman.PKGMAN, "release_interfaces", {})
    served["https://api.github.com/repos/CamouBrowser/camouwolf/releases"] = [
        _release("v156.0.1-beta.40", "beta.40", {"interface": NEWER}, served),
        _release("v156.0.1-beta.39", "beta.39", {"interface": CONSTRAINTS.INTERFACE}, served),
    ]
    root = tmp_path / "cache"
    root.mkdir()
    (root / "repo_cache.json").write_text(json.dumps({"repos": [], "incompatible": []}))
    monkeypatch.setattr(pkgman.PKGMAN, "install_dir", root)
    official = pkgman.RepoConfig.get_default()
    monkeypatch.setattr(pkgman.RepoConfig, "load_repos", staticmethod(lambda: [official]))

    cli._do_sync(spoof_os="lin", spoof_arch="x86_64")

    cache = json.loads((root / "repo_cache.json").read_text())
    assert [v["build"] for v in cache["repos"][0]["versions"]] == ["beta.39"]
    assert cache["incompatible"] == [
        {"repo": official.name, "version": "156.0.1", "build": "beta.40", "interface": NEWER}
    ]
    assert "v156.0.1-beta.40 needs a newer camouwolf package" in capsys.readouterr().out
