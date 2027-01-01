"""The installer's check of the wallet's key
(roles/validate_config_file/tasks/main.yml, read by its path): each task whose
result or command holds the config file or its PRIVATE_KEY carries
`no_log: true`, so that ansible writes neither to the screen nor to the
installer's log, on a failure as under -v; the key's check fails no task by
itself, and the task after it fails with one fixed sentence where no address
was derived."""
import re
from pathlib import Path

TASKS = Path(__file__).resolve().parents[2] / "roles" / "validate_config_file" / "tasks" / "main.yml"
# What holds the config file's content or the key: the file read, the map of
# its lines and the output of the key's check.
SECRETS = ("config_file_name", "config_file_output", "config_file_map", "PRIVATE_KEY", "ethkey_info")
# The tasks that read of the check's output its exit code, and the address it
# derived.
READERS = ("Fail if no address was derived from the private key", "Extract public address from ethkey info")


def tasks():
    """[(name, the lines of the task)] of the role, in their order."""
    blocks = re.split(r"(?m)^- (?=name: )", TASKS.read_text(encoding="utf-8"))[1:]
    return [(block.splitlines()[0][len("name: "):], [line for line in block.splitlines()[1:] if line.strip()])
            for block in blocks]


def test_each_task_that_holds_the_config_file_or_the_key_is_kept_out_of_the_log():
    holding = [name for name, lines in tasks() if any(
        secret in line for line in lines for secret in SECRETS) and name not in READERS]
    assert holding == ["Get config file", "Create map from string", "Get ethkey info with error handling"]
    for name, lines in tasks():
        assert ("  no_log: true" in lines) == (name in holding), name
    # The two readers take the check's exit code and its output's address line.
    readers = {name: [line for line in lines if "ethkey_info" in line] for name, lines in tasks() if name in READERS}
    assert sorted(readers) == sorted(READERS) and all(len(named) == 1 for named in readers.values())
    assert readers[READERS[0]] == ["  when: ethkey_info.rc | default(1) != 0"]


def test_a_key_whose_check_did_not_pass_ends_the_play_with_one_sentence_that_holds_no_value():
    named = tasks()
    names = [name for name, _ in named]
    check = names.index("Get ethkey info with error handling")
    assert "  failed_when: false" in named[check][1] and "  register: ethkey_info" in named[check][1]
    name, lines = named[check + 1]
    assert name == "Fail if no address was derived from the private key"
    assert lines == ['  fail:', '    msg: "No address was derived from the PRIVATE_KEY line of the config file: its value '
                                'is no private key of 64 hexadecimal digits, or roles/validate_config_file/files/ethkey '
                                'did not run on this host."', '  when: ethkey_info.rc | default(1) != 0']
    assert "{{" not in "".join(lines)
    # Nothing reads the check's output before it.
    assert names[check + 2] == "Extract public address from ethkey info"
