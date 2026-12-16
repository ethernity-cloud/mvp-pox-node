"""utils.run_subprocess_bounded: the agent's bounded commands (the docker
image inspects of etny-node.py) give their exit code and their stdout alone,
and (None, '') when they cannot run or do not end in time."""
import sys

from utils import run_subprocess_bounded


def test_the_exit_code_and_the_stdout_alone():
    code, output = run_subprocess_bounded(
        [sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"], 30)
    assert (code, output.splitlines()) == (3, ["out"])


def test_a_command_that_does_not_end_in_time_gives_none():
    assert run_subprocess_bounded([sys.executable, "-c", "import time; time.sleep(30)"], 0.5) == (None, "")


def test_a_command_that_cannot_run_gives_none(tmp_path):
    assert run_subprocess_bounded([str(tmp_path / "no-such-command")], 5) == (None, "")
