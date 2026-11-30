"""Updating itself: version comparison, once a day, opt-out, offline, installs without pipx, and running again."""

import io
import json

import pytest

from phaneris_cli import __version__, store, update
from phaneris_cli import main as cli

PIPX = "/home/pat/.local/share/pipx/venvs/phaneris-cli"
VENV = "/home/pat/project/.venv"
NOW = 1_800_000_000.0


@pytest.fixture(autouse=True)
def config_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(store, "CONFIG", str(tmp_path / "config.json"))
    monkeypatch.delenv("PHANERIS_NO_UPDATE", raising=False)
    return tmp_path


class Calls:
    def __init__(self, returncode=0):
        self.run, self.exec, self.returncode = [], [], returncode

    def runner(self, cmd, **kw):
        self.run.append(cmd)
        return type("Done", (), {"returncode": self.returncode})()

    def execv(self, path, args, env):
        self.exec.append((path, args, env))


def go(latest="99.0.0", prefix=PIPX, now=NOW, env=None, calls=None, **kw):
    calls = calls or Calls()
    err = io.StringIO()
    result = update.check(["T-000003", "SCR"], "https://example.test", interactive=True, env=env or {}, now=now,
                          fetch=lambda server: latest, run=calls.runner, execv=calls.execv, prefix=prefix, err=err, **kw)  # fmt: skip
    return result, err.getvalue(), calls


def test_versions_compare_by_number():
    assert update.newer("0.9.10", "0.9.9") and update.newer("0.10.0", "0.9.9") and update.newer("1.0", "0.9.9")
    assert not update.newer("0.9.5", "0.9.5") and not update.newer("0.9.4", "0.9.5") and not update.newer("0.9.5", "0.9.5.0")
    assert update.newer("0.9.6rc1", "0.9.5") and update.parse("v0.9.5+local") == (0, 9, 5)
    assert not update.newer("", "0.9.5") and not update.newer("soon", "0.9.5") and update.parse(None) is None


def test_a_newer_version_upgrades_with_pipx_and_runs_the_same_command_again():
    result, said, calls = go()
    assert result == "updated"
    assert said == f"Updating phaneris {__version__} to 99.0.0 ...\n"
    assert calls.run == [["pipx", "upgrade", "phaneris-cli"]]
    ((path, args, env),) = calls.exec
    assert args[1:] == ["-m", "phaneris_cli", "T-000003", "SCR"] and env["PHANERIS_NO_UPDATE"] == "1"  # the new copy does not check again


def test_at_most_once_a_day(config_dir):
    assert go()[0] == "updated"
    assert json.loads((config_dir / "config.json").read_text())["update_checked_at"] == NOW
    assert go(now=NOW + 60)[0] == "not due"
    assert go(now=NOW + update.DAY - 1)[0] == "not due"
    assert go(now=NOW + update.DAY)[0] == "updated"


def test_nothing_newer_says_nothing():
    result, said, calls = go(latest=__version__)
    assert (result, said, calls.run, calls.exec) == ("current", "", [], [])


def test_offline_or_an_older_server_says_nothing():
    result, said, calls = go(latest=None)
    assert (result, said, calls.run) == ("offline", "", [])
    assert update.latest("http://127.0.0.1:9", timeout=0.5) is None  # nothing listening: no error, no wait


def test_turned_off_by_setting_or_environment():
    assert go(env={"PHANERIS_NO_UPDATE": "1"})[0] == "off"
    store.write_config({"auto_update": False})
    result, said, calls = go()
    assert (result, said, calls.run) == ("off", "", [])


def test_never_with_json_in_the_window_or_from_a_script():
    assert go(as_json=True)[0] == "skip" and go(window=True)[0] == "skip"
    err = io.StringIO()
    assert update.check([], "https://example.test", interactive=False, env={}, fetch=lambda s: "99.0.0", err=err) == "skip"
    assert store.read_config() == {}  # not even counted as a check


def test_without_pipx_it_prints_the_command_and_carries_on():
    result, said, calls = go(prefix=VENV)
    assert result == "told" and calls.run == [] and calls.exec == []
    assert said == f'phaneris 99.0.0 is out (this is {__version__}). Update with: python3 -m pip install --upgrade "{update.INSTALL}"\n'
    assert update.by_pipx(PIPX) and not update.by_pipx(VENV)


def test_a_failed_upgrade_carries_on_with_this_version():
    result, said, calls = go(calls=Calls(returncode=1))
    assert result == "told" and calls.exec == []
    assert said.endswith(f"The update did not finish; carrying on with {__version__}. Update with: pipx upgrade phaneris-cli\n")


def test_config_turns_it_off_and_on(capsys):
    cli.main(["config", "auto-update", "off"])
    assert store.read_config()["auto_update"] is False and "auto-update off" in capsys.readouterr().out
    cli.main(["config", "auto-update", "on"])
    assert store.read_config()["auto_update"] is True
    capsys.readouterr()
    cli.main(["--json", "config"])
    assert json.loads(capsys.readouterr().out) == {"auto_update": True}


def test_every_command_checks_first_except_the_guide_version_and_config(monkeypatch):
    seen = []
    monkeypatch.setattr(update, "check", lambda argv, server, **kw: seen.append((argv, kw)))
    for argv in (["guide"], ["version"], ["config"]):
        try:
            cli.main(argv)
        except SystemExit:
            pass
    assert seen == []
    with pytest.raises(SystemExit):
        cli.main(["whoami"])  # not signed in here; the check still came first
    assert seen == [(["whoami"], {"as_json": False})]
