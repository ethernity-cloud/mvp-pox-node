"""utils.run_subprocess_status runs a command for at most its time limit
and returns its exit code with its stdout and stderr merged, in the
environment given as `env`, and in the process's own without one;
utils.run_ended_at ends a command still running at its limit, its whole
process group on POSIX (SIGTERM, then SIGKILL COMMAND_KILL_SECONDS later),
and gives the exit code None with the output read until then. These tests
run real Python children. On Windows a command is ended as one process (os
has no killpg) and the test of the group's end is skipped; on POSIX that
test shows a child the command started in its group ended with it."""
import logging
import os
import sys
import time

import pytest

import utils
from utils import run_ended_at, run_subprocess_status

PROGRAM = "import sys; print('out'); print('err: oops', file=sys.stderr); sys.exit(3)"
# Prints the two variables the environment tests set, None for one that is absent.
PRINT_VARIABLES = "import os; print(os.environ.get('ETNY_TEST_GIVEN'), os.environ.get('ETNY_TEST_KEPT'))"


def test_the_status_run_returns_the_exit_code_and_the_merged_output():
    code, output = run_subprocess_status([sys.executable, '-c', PROGRAM], 30, logging.getLogger('test'))
    assert code == 3
    assert 'out' in output and 'err: oops' in output


def test_a_clean_run_returns_zero_and_a_run_without_a_logger_logs_nothing():
    assert run_subprocess_status([sys.executable, '-c', "print('ok')"], 30, None) == (0, 'ok' + os.linesep)


def test_the_status_run_hands_the_command_the_given_environment_and_the_process_own_without_one(monkeypatch):
    monkeypatch.delenv('ETNY_TEST_GIVEN', raising=False)
    monkeypatch.setenv('ETNY_TEST_KEPT', 'kept')
    command = [sys.executable, '-c', PRINT_VARIABLES]
    code, output = run_subprocess_status(command, 30, logging.getLogger('test'),
                                         env={**os.environ, 'ETNY_TEST_GIVEN': '8'})
    assert (code, output.strip()) == (0, '8 kept')
    code, output = run_subprocess_status(command, 30, logging.getLogger('test'))
    assert (code, output.strip()) == (0, 'None kept')


def test_a_command_still_running_at_its_limit_is_ended_with_what_it_printed():
    started = time.monotonic()
    code, output = run_subprocess_status(
        [sys.executable, '-u', '-c', "import time; print('began'); time.sleep(60)"], 1, None)
    assert code is None and output.strip() == 'began'
    assert time.monotonic() - started < 1 + utils.COMMAND_KILL_SECONDS + 5


def test_a_command_that_takes_no_sigterm_is_killed_after_the_grace(monkeypatch):
    monkeypatch.setattr(utils, 'COMMAND_KILL_SECONDS', 1)
    program = ("import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN) "
               "if hasattr(signal, 'SIGTERM') else None; print('began', flush=True); time.sleep(60)")
    started = time.monotonic()
    code, output = run_ended_at([sys.executable, '-c', program], 1, True)
    assert code is None and output.strip() == 'began'
    assert time.monotonic() - started < 10


@pytest.mark.skipif(not hasattr(os, 'killpg'), reason="os has no killpg here (Windows): a command is ended as one "
                                                       "process")
def test_the_commands_process_group_is_ended_with_it(tmp_path):
    marker = tmp_path / 'grandchild'
    grandchild = f"import time; time.sleep(3); open({str(marker)!r}, 'w').write('alive')"
    program = (f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {grandchild!r}]); "
               f"time.sleep(60)")
    assert run_ended_at([sys.executable, '-c', program], 1, True)[0] is None
    time.sleep(4)
    assert not marker.exists()


def test_a_limit_of_zero_or_less_starts_nothing(tmp_path):
    marker = tmp_path / 'started'
    program = f"open({str(marker)!r}, 'w').write('started')"
    assert run_ended_at([sys.executable, '-c', program], 0, True) == (None, '')
    assert run_ended_at([sys.executable, '-c', program], -5, False) == (None, '')
    assert not marker.exists()


def test_a_command_that_cannot_be_started_gives_none(tmp_path):
    assert run_subprocess_status([str(tmp_path / 'no-such-command')], 5, None) == (None, '')
