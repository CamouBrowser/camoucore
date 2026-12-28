"""A launcher's command line (camoucore.launcher.cli), for a Firefox and a Chromium launcher.

`fetch` installs a named build with one GitHub API call, and fails loudly. A
fetch that names its build, explicitly or through the release's browser pin,
reads that build's release by tag instead of syncing every repository first.
The sync spent a request per source on every fetch, which exhausted the
unauthenticated API quota on shared CI runners, and it reads only the newest
page of releases, so an older build could not be found at all (camoucat#919).
Every fetch that installs nothing exits non-zero, so CI stops at the step
that failed.
"""

import json
from pathlib import Path

import pytest
import requests
from click.testing import CliRunner
from yaml import safe_dump

from camoucore import geolocation
from camoucore.launcher import cli as core_cli
from camoucore.launcher.cli import Cli
from camoucore.launcher.multiversion import InstalledVersion
from launchers import API

GEOIP_DEFAULT = "GeoIP AIO by daijro"


def invoke(launcher, *args, **kwargs):
    return CliRunner().invoke(launcher.cli.group, list(args), **kwargs)


# --------------------------------------------------------------------------
# list
# --------------------------------------------------------------------------


def test_list_all_shows_the_path_of_an_installed_build(launcher, monkeypatch):
    install = Path("/cache/browsers/official/152.0.4-beta.30")
    installed = InstalledVersion(
        repo_name="official", version=launcher.Version(build="beta.30", version="152.0.4"), path=install
    )
    cache = {"repos": [{"name": "official", "versions": [{"version": "152.0.4", "build": "beta.30"}]}]}
    monkeypatch.setattr(launcher.cli, "ensure_synced", lambda: True)
    monkeypatch.setattr(launcher.multiversion, "load_repo_cache", lambda: cache)
    monkeypatch.setattr(launcher.multiversion, "list_installed", lambda: [installed])

    result = invoke(launcher, "list", "all", "--path")

    assert result.exit_code == 0, result.output
    assert str(install) in result.output


def test_messages_name_the_launcher(launcher):
    result = invoke(launcher, "list", "all")
    assert result.exit_code == 0, result.output
    assert f"No repo cache found. Run '{launcher.name} sync' first." in result.output

    result = invoke(launcher, "fetch", "--help")
    assert f"{launcher.name} fetch official/156.0.1-beta.33  # install specific version" in result.output


def installed(monkeypatch, versions):
    """Only `versions`, {distribution: version}, are installed."""
    from importlib import metadata

    def version(name):
        if name not in versions:
            raise metadata.PackageNotFoundError(name)
        return versions[name]

    monkeypatch.setattr(metadata, "version", version)


@pytest.mark.parametrize("alias", [False, True])
def test_version_shows_the_installed_package_and_camoucore_apart(launcher, monkeypatch, alias):
    """The launcher's row is the package the user installed, the browser
    repository's wrapper under the launcher's name or an alias's, not camoucore (#63)."""
    wrapper = launcher.product.aliases[0] if alias else launcher.name
    installed(monkeypatch, {wrapper: "0.5.11", "camoucore": "0.8.1"})
    result = invoke(launcher, "version")
    assert result.exit_code == 0, result.output
    rows = [line.split() for line in result.output.splitlines()]
    assert [launcher.product.title, "v0.5.11"] in rows
    assert ["camoucore", "v0.8.1"] in rows


def test_version_without_a_wrapper_shows_camoucore_alone(launcher, monkeypatch):
    installed(monkeypatch, {"camoucore": "0.8.1"})
    result = invoke(launcher, "version")
    assert result.exit_code == 0, result.output
    rows = [line.split() for line in result.output.splitlines()]
    assert [launcher.product.title, "?"] in rows
    assert ["camoucore", "v0.8.1"] in rows


# --------------------------------------------------------------------------
# GeoIP: an explicit source that is gone from the list
# --------------------------------------------------------------------------


@pytest.fixture
def geoip_cache(tmp_path, monkeypatch):
    cache = tmp_path / "geoip"
    cache.mkdir()
    monkeypatch.setattr(geolocation, "GEOIP_DIR", cache)
    monkeypatch.setattr(geolocation, "MMDB_DIR", cache / "mmdb")
    monkeypatch.setattr(geolocation, "GEOIP_CONFIG", cache / "config.yml")
    (cache / "config.yml").write_text(safe_dump({"name": "Gone", "explicit": True}))
    return cache


def test_an_explicit_source_missing_from_the_list_can_be_replaced_from_the_cli(launcher, geoip_cache, monkeypatch):
    monkeypatch.setattr(core_cli, "inquirer_select", lambda choices, message: dict(choices)[GEOIP_DEFAULT])
    launcher.cli.select_geoip_source()
    assert geolocation.load_geoip_config()["name"] == GEOIP_DEFAULT


def test_the_cli_reports_an_explicit_source_missing_from_the_list(launcher, geoip_cache, monkeypatch, capsys):
    monkeypatch.setattr(core_cli, "ALLOW_GEOIP", True)
    monkeypatch.setattr(core_cli, "GEOIP_DIR", geoip_cache)
    monkeypatch.setattr(launcher.multiversion, "print_tree", lambda **_: None)

    info = launcher.cli.version_info()
    info.geoip()
    info.console.print(info.t)
    assert "'Gone' not found" in " ".join(capsys.readouterr().out.split())

    result = invoke(launcher, "list")
    assert result.exit_code == 0, result.output
    assert "'Gone' not found" in result.output


# --------------------------------------------------------------------------
# sync
# --------------------------------------------------------------------------


def _release(launcher, served, tag, build, version="156.0.1", prerelease=False, interface=None):
    manifest = f"https://example.invalid/{tag}/manifest.json"
    served[manifest] = {"interface": interface or launcher.constraints.INTERFACE}
    return {
        "tag_name": tag,
        "prerelease": prerelease,
        "assets": [
            {"name": f"{launcher.name}-{version}-{build}-lin.x86_64.zip",
             "browser_download_url": f"https://example.invalid/{tag}/browser.zip",
             "digest": "sha256:" + "ab" * 32,
             "created_at": "2026-10-01T00:00:00Z"},
            {"name": "manifest.json", "id": tag, "browser_download_url": manifest},
        ],
    }


@pytest.fixture
def github(launcher, monkeypatch):
    """Serve URLs from a dict (anything else is a 404), and record every request."""
    served, requested = {}, []

    class Response:
        def __init__(self, url):
            self.url = url
            self.status_code = 200 if url in served else 404

        def raise_for_status(self):
            if self.status_code != 200:
                raise requests.HTTPError(f"404 Client Error: Not Found for url: {self.url}", response=self)

        def json(self):
            return served[self.url]

    def get(url, **_kwargs):
        requested.append(url)
        return Response(url)

    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(launcher.pkgman, "os_name", "lin")
    monkeypatch.setattr(launcher.RepoConfig, "get_arch", lambda self, spoof_arch=None: spoof_arch or "x86_64")
    return served, requested


def test_sync_keeps_builds_needing_an_upgrade_out_of_the_installable_list(launcher, github, capsys):
    served, _ = github
    newer = launcher.constraints.INTERFACE + 1
    served[API] = [
        _release(launcher, served, "v156.0.1-beta.40", "beta.40", interface=newer),
        _release(launcher, served, "v156.0.1-beta.39", "beta.39"),
    ]

    launcher.cli.do_sync(spoof_os="lin", spoof_arch="x86_64")

    cache = json.loads(launcher.multiversion.repo_cache_file.read_text())
    official = launcher.RepoConfig.get_default()
    assert [v["build"] for v in cache["repos"][0]["versions"]] == ["beta.39"]
    assert cache["incompatible"] == [
        {"repo": official.name, "version": "156.0.1", "build": "beta.40", "interface": newer}
    ]
    assert f"v156.0.1-beta.40 needs a newer {launcher.name} package" in capsys.readouterr().out


# --------------------------------------------------------------------------
# fetch
# --------------------------------------------------------------------------


@pytest.fixture
def installs(launcher, monkeypatch):
    """Record what fetch would install, with an empty cache and no pin."""
    installed = []

    class Update:
        def __init__(self, repo_config=None, selected_version=None):
            self.repo_config, self.selected = repo_config, selected_version

        def update(self, replace=False, i_know_what_im_doing=False):
            installed.append((self.repo_config.name, self.selected.version.full_string, i_know_what_im_doing))

    monkeypatch.setattr(launcher.cli, "update", Update)
    for name in ("ensure_browserforge_data", "download_mmdb"):
        monkeypatch.setattr(core_cli, name, lambda *a, **k: None)
    return installed


def _api_requests(requested):
    return [url for url in requested if url.startswith("https://api.github.com/")]


def test_a_named_build_is_fetched_with_one_api_call(launcher, github, installs):
    served, requested = github
    served[f"{API}/tags/v156.0.1-beta.33"] = _release(launcher, served, "v156.0.1-beta.33", "beta.33")

    result = invoke(launcher, "fetch", "official/156.0.1-beta.33")

    assert result.exit_code == 0, result.output
    assert _api_requests(requested) == [f"{API}/tags/v156.0.1-beta.33"]
    assert installs == [("Official", "156.0.1-beta.33", False)]


def test_a_fetch_keeps_what_else_the_cache_folder_holds(launcher, github, installs):
    served, _ = github
    served[f"{API}/tags/v156.0.1-beta.33"] = _release(launcher, served, "v156.0.1-beta.33", "beta.33")
    profile = launcher.root / "pro" / "profiles" / "mine" / "cookies.sqlite"
    profile.parent.mkdir(parents=True)
    profile.write_text("mine")

    result = invoke(launcher, "fetch", "official/156.0.1-beta.33")

    assert result.exit_code == 0, result.output
    assert installs == [("Official", "156.0.1-beta.33", False)]
    assert profile.read_text() == "mine"


def test_the_paired_build_is_fetched_with_one_api_call(launcher, github, installs):
    served, requested = github
    launcher.pins.own_file.write_text(json.dumps({
        "tag": "v156.0.1-beta.33", "repo": "owner/browser", "repo_name": "Official",
        "version": "156.0.1", "build": "beta.33",
    }))
    served[f"{API}/tags/v156.0.1-beta.33"] = _release(
        launcher, served, "v156.0.1-beta.33", "beta.33", prerelease=True
    )

    result = invoke(launcher, "fetch")

    assert result.exit_code == 0, result.output
    assert _api_requests(requested) == [f"{API}/tags/v156.0.1-beta.33"]
    assert installs == [("Official", "156.0.1-beta.33", True)]


def test_a_checkouts_empty_pin_does_not_turn_a_paired_fetch_into_the_stable_channel(
    launcher, github, installs, tmp_path, monkeypatch
):
    """camoucat#1186: CI stamped the installed driver with prerelease beta.44 and
    ran `python -m camoufox fetch` from the browser repository's checkout. Its
    `camoufox_pin/browser-pin.json` (`{}`) came first on sys.path, the pin read
    as none, and fetch installed the stable channel's newest build, beta.43."""
    import sys

    served, _ = github
    launcher.pins.own_file.write_text(json.dumps({
        "tag": "v156.0.1-beta.34", "repo": "owner/browser", "repo_name": "Official",
        "version": "156.0.1", "build": "beta.34",
    }))
    checkout = tmp_path / "checkout"
    wrapper_pin = launcher.pins.wrapper_packages[0]
    (checkout / wrapper_pin).mkdir(parents=True)
    (checkout / wrapper_pin / "__init__.py").write_text("")
    (checkout / wrapper_pin / "browser-pin.json").write_text("{}")
    monkeypatch.syspath_prepend(str(checkout))
    monkeypatch.setitem(sys.modules, wrapper_pin, None)
    del sys.modules[wrapper_pin]
    served[f"{API}/tags/v156.0.1-beta.34"] = _release(
        launcher, served, "v156.0.1-beta.34", "beta.34", prerelease=True
    )
    # What the stable channel would have given: an older, stable release.
    served[API] = [_release(launcher, served, "v156.0.1-beta.33", "beta.33")]

    result = invoke(launcher, "fetch")

    assert result.exit_code == 0, result.output
    assert installs == [("Official", "156.0.1-beta.34", True)]


def test_a_build_without_its_own_tag_is_found_by_syncing(launcher, github, installs):
    """Early alphas were published under other tags (v146-hardware holds 146.0.1-alpha.25)."""
    served, _ = github
    served[API] = [_release(launcher, served, "v146-hardware", "alpha.25", version="146.0.1")]

    result = invoke(launcher, "fetch", "official/146.0.1-alpha.25")

    assert result.exit_code == 0, result.output
    assert installs == [("Official", "146.0.1-alpha.25", False)]


def test_a_build_that_does_not_exist_fails_the_fetch(launcher, github, installs):
    served, _ = github
    served[API] = []

    result = invoke(launcher, "fetch", "official/156.0.1-beta.99")

    assert result.exit_code != 0
    assert "not found" in result.output
    assert installs == []


def test_a_failed_install_fails_the_fetch(launcher, github, installs, monkeypatch):
    served, _ = github
    served[f"{API}/tags/v156.0.1-beta.33"] = _release(launcher, served, "v156.0.1-beta.33", "beta.33")

    def broken(self, replace=False, i_know_what_im_doing=False):
        raise requests.HTTPError("404 Client Error: Not Found for url: https://example.invalid/browser.zip")

    monkeypatch.setattr(launcher.cli.update, "update", broken)

    result = invoke(launcher, "fetch", "official/156.0.1-beta.33")

    assert result.exit_code != 0
    assert "Release not found (404)" in result.output
    assert f"Run '{launcher.name} sync' to refresh available versions." in result.output


def test_a_rate_limited_lookup_fails_the_fetch(launcher, github, installs, monkeypatch):
    def limited(url, **_kwargs):
        response = requests.Response()
        response.status_code, response.url = 403, url
        response.reason = "rate limit exceeded"
        return response

    monkeypatch.setattr(requests, "get", limited)

    result = invoke(launcher, "fetch", "official/156.0.1-beta.33")

    assert result.exit_code != 0
    assert "403" in result.output
    assert installs == []


def test_an_unconfirmed_prerelease_fails_the_fetch(launcher, github, installs, monkeypatch):
    """CI has no terminal to answer the prerelease prompt; the fetch must not pass."""
    served, _ = github
    served[f"{API}/tags/v158.0-beta.40"] = _release(
        launcher, served, "v158.0-beta.40", "beta.40", version="158.0", prerelease=True
    )
    monkeypatch.setattr(launcher.cli, "update", launcher.Update)
    monkeypatch.setattr(launcher.pkgman, "installed_verstr", lambda: None)
    monkeypatch.setattr(launcher.Fetcher, "install", lambda self, replace=False: installs.append(self.verstr))

    result = invoke(launcher, "fetch", "official/158.0-beta.40", input="")

    assert result.exit_code != 0
    assert "Installation cancelled." in result.output
    assert installs == []


def test_fetch_installs_the_default_addons_of_a_launcher_that_has_them(launcher, github, installs, monkeypatch):
    served, _ = github
    served[f"{API}/tags/v156.0.1-beta.33"] = _release(launcher, served, "v156.0.1-beta.33", "beta.33")
    fetched = []
    monkeypatch.setattr(launcher.cli, "fetch_default_addons", lambda: fetched.append(True))

    result = invoke(launcher, "fetch", "official/156.0.1-beta.33")

    assert result.exit_code == 0, result.output
    assert fetched == [True]


def test_a_failed_addon_install_fails_the_fetch(launcher, github, installs, monkeypatch):
    served, _ = github
    served[f"{API}/tags/v156.0.1-beta.33"] = _release(launcher, served, "v156.0.1-beta.33", "beta.33")

    def broken():
        raise ValueError("sha256 mismatch")

    monkeypatch.setattr(launcher.cli, "fetch_default_addons", broken)

    result = invoke(launcher, "fetch", "official/156.0.1-beta.33")

    assert result.exit_code != 0
    assert "Error installing the default addons: sha256 mismatch" in result.output


# --------------------------------------------------------------------------
# defaults
# --------------------------------------------------------------------------


def test_defaults_writes_the_users_copy_once(launcher, tmp_path, monkeypatch):
    user = tmp_path / "config" / "defaults.json"
    monkeypatch.setenv(launcher.product.env_var("DEFAULTS"), str(user))

    result = invoke(launcher, "defaults")

    assert result.exit_code == 0, result.output
    assert result.output.strip() == str(user)
    assert user.read_text() == launcher.cli.defaults_file.read_text()

    user.write_text('{"telemetry": false}')
    invoke(launcher, "defaults")
    assert user.read_text() == '{"telemetry": false}'


def test_a_launcher_without_launch_defaults_has_no_defaults_command(launcher):
    cli = Cli(
        launcher.pkgman,
        update=launcher.Update,
        example_version='156.0.1-beta.33',
        browser=launcher.cli.browser,
        launch_server=launcher.cli.launch_server,
        virtual_gpu=launcher.cli.virtual_gpu,
    )
    assert 'defaults' not in cli.group.commands
    assert 'defaults' in launcher.cli.group.commands
