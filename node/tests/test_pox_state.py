"""A network's state of another PoX (cache_config.CacheConfig.pox_state,
pox_state_paths; etny-node.py __reset_state_of_another_pox): every file and
folder CacheConfig names under a network's base path is state of the PoX
contract.txt names, or the pin cache; where contract.txt names another PoX,
the state is removed, the orders' folders with all they hold, the pin cache
and what it names stay, and contract.txt then names the network's PoX.
Driven on an EtnyPoXNode built without __init__ over a CacheConfig of a
temporary folder."""
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

import utils
from cache_config import ORDERS_DIR, POX_FILE, CacheConfig

NODE = Path(__file__).resolve().parents[1]
TRUSTEDZONE = "etny-pynithy-testnet-pox20"
OLD = "0x" + "aa" * 20
NEW = "0x" + "Bb" * 20
CID = utils.unixfs_cid(b"a file the pin cache names")


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def named_paths(config):
    """{name: path} of every path CacheConfig names under its base path: its
    attributes that are such paths, and a trustedzone's two tested LAS
    files."""
    named = {name: value for name, value in vars(config).items()
             if isinstance(value, Path) and config.base_path in value.parents}
    named["tested_las_filepath"] = config.tested_las_filepath(TRUSTEDZONE)
    named["tested_las_id_filepath"] = config.tested_las_id_filepath(TRUSTEDZONE)
    return named


def test_every_path_cache_config_names_under_the_base_path_is_state_of_the_pox_or_the_pin_cache(tmp_path):
    config = CacheConfig(str(tmp_path / "bloxberg_testnet_pox20"))
    config.tested_las_filepath(TRUSTEDZONE).write_text("")
    config.tested_las_id_filepath(TRUSTEDZONE).write_text("{}")
    state = config.pox_state_paths()
    for name, path in named_paths(config).items():
        assert (path in state) != (path == config.ipfs_cache_filepath), name
    assert {path.name for path in config.pox_state} == {
        "esr_progress.json", "capability.json", "bench.json", "gas_profile.json",
        "farm.json", ORDERS_DIR, "record.json", "standing.json", "placement.json", "verdicts.json",
        "acceptance.json", "keeper.json", "own_handover.json", "certified_builds.json"}


def laid_out(config):
    """(state, kept): every path of the PoX's state written under the base
    path (the state files, an order's folder with its
    placement record, a trustedzone's tested LAS files), and what stays: the
    pin cache, a file named by a CID, the spool of pending pins and the
    record of the enclave images."""
    for path in config.pox_state:
        if path.name == ORDERS_DIR:
            (path / "5").mkdir(parents=True)
            (path / "5" / "placed_at").write_text("1")
        else:
            path.write_text("{}")
    config.tested_las_filepath(TRUSTEDZONE).write_text("")
    config.tested_las_id_filepath(TRUSTEDZONE).write_text("{}")
    kept = [config.ipfs_cache_filepath, config.base_path / CID, config.base_path / "pending_pins" / CID,
            config.base_path / utils.ENCLAVE_IMAGES_MARKER]
    for path in kept:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("kept")
    return config.pox_state_paths(), kept


def node_on(agent, tmp_path):
    node = object.__new__(agent.EtnyPoXNode)
    node.cache_config = CacheConfig(str(tmp_path / "bloxberg_testnet_pox20"))
    return node


def reset(node, address=NEW):
    node._EtnyPoXNode__reset_state_of_another_pox(SimpleNamespace(contract_address=address))


def test_the_state_of_another_pox_is_removed_and_the_pin_cache_stays(agent, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    node = node_on(agent, tmp_path)
    state, kept = laid_out(node.cache_config)
    (node.cache_config.base_path / POX_FILE).write_text(OLD)
    reset(node)
    assert [path for path in state if path.exists()] == []
    assert all(path.read_text() == "kept" for path in kept)
    assert (node.cache_config.base_path / POX_FILE).read_text() == NEW.lower()
    assert f"The PoX changed from {OLD} to {NEW.lower()}: the network's state of {OLD} is removed" in caplog.text


@pytest.mark.parametrize("named", [NEW.upper().replace("0X", "0x"), None], ids=["the same PoX", "no file"])
def test_the_state_of_the_same_pox_or_of_a_folder_without_the_file_stays(agent, tmp_path, named):
    node = node_on(agent, tmp_path)
    state, kept = laid_out(node.cache_config)
    if named is not None:
        (node.cache_config.base_path / POX_FILE).write_text(named)
    reset(node)
    assert all(path.exists() for path in state + kept)
    assert (node.cache_config.base_path / POX_FILE).read_text().lower() == NEW.lower()


def test_a_removal_that_raises_leaves_the_file_naming_the_other_pox(agent, tmp_path, monkeypatch):
    node = node_on(agent, tmp_path)
    laid_out(node.cache_config)
    (node.cache_config.base_path / POX_FILE).write_text(OLD)

    def refused(path):
        raise PermissionError(f"refused: {path}")

    monkeypatch.setattr(agent.shutil, "rmtree", refused)
    with pytest.raises(PermissionError):
        reset(node)
    assert (node.cache_config.base_path / POX_FILE).read_text() == OLD
