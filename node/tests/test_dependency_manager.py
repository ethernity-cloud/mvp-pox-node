"""dependency_manager: config.py calls check_dependencies at every start of
the agent (its import), and check_dependencies runs ensure_packages, which
installs every package of REQUIRED_PACKAGES that is missing or not at its
pinned version and then restarts the agent; with every package at its pin it
installs nothing. python-dotenv is no required package, and no module of the
agent imports dotenv. The module is loaded from its path: conftest.py stands
in for it under its name."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

NODE = Path(__file__).resolve().parents[1]


@pytest.fixture
def manager():
    spec = importlib.util.spec_from_file_location("dependency_manager_under_test", NODE / "dependency_manager.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def installs(monkeypatch, manager, installed):
    """(packages installed, restarts) of ensure_packages run by
    check_dependencies when the installed versions are `installed`
    ({package: version or None}); pip and the restart are recorded, not
    run."""
    done = {"installed": [], "restarts": 0}
    monkeypatch.setattr(manager, "get_installed_version", lambda package: installed[package])
    monkeypatch.setattr(manager, "install_packages", lambda packages: done["installed"].extend(packages))

    def restart():
        done["restarts"] += 1

    monkeypatch.setattr(manager, "restart_script", restart)
    manager.check_dependencies()
    return done["installed"], done["restarts"]


def test_check_dependencies_runs_ensure_packages(monkeypatch, manager):
    calls = []
    monkeypatch.setattr(manager, "ensure_packages", lambda: calls.append("ensure_packages"))
    manager.check_dependencies()
    assert calls == ["ensure_packages"]


def test_every_package_at_its_pin_installs_nothing(monkeypatch, manager):
    assert installs(monkeypatch, manager, dict(manager.REQUIRED_PACKAGES)) == ([], 0)


def test_a_package_missing_or_off_its_pin_is_installed_and_the_agent_restarted(monkeypatch, manager):
    installed = {**manager.REQUIRED_PACKAGES, "web3": "5.31.1", "minio": None}
    assert installs(monkeypatch, manager, installed) == (
        [f"minio=={manager.REQUIRED_PACKAGES['minio']}", f"web3=={manager.REQUIRED_PACKAGES['web3']}"], 1)


def test_python_dotenv_is_no_required_package_and_no_module_imports_dotenv(manager):
    assert "python-dotenv" not in manager.REQUIRED_PACKAGES
    for path in NODE.glob("*.py"):
        assert "dotenv" not in path.read_text(encoding="utf-8"), path.name


def test_the_agents_start_runs_the_check(tmp_path):
    # config.py's import, with a dependency_manager that records the call.
    program = ("import sys, types\n"
               "sys.modules['dependency_manager'] = types.SimpleNamespace("
               "check_dependencies=lambda: print('check_dependencies'))\n"
               "sys.path.insert(0, sys.argv[1])\n"
               "import config\n")
    done = subprocess.run([sys.executable, "-c", program, str(NODE)], cwd=tmp_path, capture_output=True, text=True,
                          timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines().count("check_dependencies") == 1
