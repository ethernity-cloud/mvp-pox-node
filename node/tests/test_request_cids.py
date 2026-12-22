"""The five strings of a DO request an order fetches are CIDs in canonical
text (utils.request_cids, utils.canonical_cid): the image tree, the compose
and the challenge (metadata1, exactly six fields of which the first is v3),
the code (metadata2 field 1) and the input (metadata3 field 1, where it is
not empty). An order of a request that fails is closed with a refusal
before anything is fetched (__run_order), and __fetch_image_tree and each
fetch of Storage refuse such a string. The
trustedzone (metadata1 field 2) is checked against the names the network
runs. Driven on EtnyPoXNode and Storage objects built without __init__: no
chain, no IPFS, no docker. Every case compares the whole temporary
directory before and after."""
import contextlib
import importlib.util
import logging
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

import compose_form
import utils
from utils import FILE_KIND, Storage

NODE = Path(__file__).resolve().parents[1]
TRUSTEDZONE = "etny-pynithy-testnet"
CLIENT = "0x" + "22" * 20
UNPINNED = "0x" + "00" * 20
TREE = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"
KEPT = "QmbmhTNmjQbQQRwMpdUZbbVvd3Q3u1qFSRjEYEsXYAKWxN"
COMPOSE = utils.unixfs_cid(b"compose")
CHALLENGE = utils.unixfs_cid(b"challenge")
CODE = utils.unixfs_cid(b"code")
INPUT = utils.unixfs_cid(b"input")
FIELDS = ("tree", "compose", "challenge", "code", "input")
# The text request_cids names each field by.
NAMES = {"tree": "image tree (metadata1 field 1)", "compose": "compose (metadata1 field 3)",
         "challenge": "challenge (metadata1 field 4)", "code": "code (metadata2 field 1)",
         "input": "input (metadata3 field 1)"}
# Top-level names under the temporary directory the agent writes legitimately
# (its caches): left out of the comparisons.
CACHES = "caches"
BAD = ["orders", "", f"{TREE} ", TREE.upper(), "Qm" + "0" * 44]
BAD_IDS = ["orders", "empty", "trailing space", "upper-case base32", "46 characters"]


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def layout(tmp_path):
    """The node's base path tmp_path/node/bloxberg_testnet with what an agent
    keeps there: a tree it extracted with its docker directory, an order's
    folder, the file of extracted trees. Returns the base path."""
    base = tmp_path / "node" / "bloxberg_testnet"
    (base / KEPT / "docker" / "registry").mkdir(parents=True)
    (base / KEPT / "docker" / "registry" / "blob").write_bytes(b"layer")
    (base / "orders" / "12").mkdir(parents=True)
    (base / "orders" / "12" / "placed_at").write_text("1")
    utils.record_extracted_image_tree(str(base), KEPT)
    (tmp_path / CACHES).mkdir()
    return base


def snapshot(root):
    """{relative path: (type, bytes of a regular file, mtime in ns)} of
    everything under `root` but CACHES, no link followed."""
    found = {}
    for directory, dirs, files in os.walk(root):
        if os.path.relpath(directory, root).split(os.sep)[0] == CACHES:
            continue
        for name in dirs + files:
            path = os.path.join(directory, name)
            relative = os.path.relpath(path, root)
            if relative == CACHES:
                continue
            status = os.lstat(path)
            content = Path(path).read_bytes() if stat.S_ISREG(status.st_mode) else None
            found[relative] = (stat.S_IFMT(status.st_mode), content, status.st_mtime_ns)
    return found


def metadata(**strings):
    """A DO request's metadata (_getDORequestMetadata) whose strings are the
    canonical CIDs but for `strings` ({field: string}); `image`, `code` and
    `data` replace metadata1, 2 and 3 whole."""
    value = {"tree": TREE, "compose": COMPOSE, "challenge": CHALLENGE, "code": CODE, "input": INPUT, **strings}
    image = strings.get("image", f"v3:{value['tree']}:{TRUSTEDZONE}:{value['compose']}:{value['challenge']}:cert")
    code = strings.get("code_metadata", f"v3:{value['code']}")
    data = strings.get("data_metadata", f"v3:{value['input']}")
    return (CLIENT, image, code, data, UNPINNED)


class Recorder:
    """A stand-in whose every attribute but those given records its name
    when called."""

    def __init__(self, calls, **given):
        self._calls = calls
        self.__dict__.update(given)

    def __getattr__(self, name):
        return lambda *args, **kwargs: self._calls.append(name)


def order_node(agent, monkeypatch, tmp_path, base):
    """(node, results, storage calls): an EtnyPoXNode whose base path is
    `base`, whose results are appended to `results` and whose storage calls
    to the list returned."""
    results, storage_calls = [], []
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("request-cids")
    node.cache_config = SimpleNamespace(base_path=base,
                                        process_orders_cache_filepath=tmp_path / CACHES / "process_order_data.json")
    node.process_order_data = {}
    node.storage = Recorder(storage_calls)
    node.add_result_to_order = lambda order_id, result, **kwargs: results.append((order_id, result)) or True
    node._EtnyPoXNode__trustedzones = {TRUSTEDZONE: "dcap"}
    node._EtnyPoXNode__integration_images = [TRUSTEDZONE]
    node._EtnyPoXNode__replication_only = False
    monkeypatch.setattr(agent.config, "skip_integration_test", True)
    monkeypatch.chdir(base)
    return node, results, storage_calls


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("value", BAD, ids=BAD_IDS)
def test_an_order_whose_string_is_no_canonical_cid_is_closed_with_a_refusal_and_nothing_is_fetched(
        agent, monkeypatch, tmp_path, field, value):
    if field == "input" and value == "":
        pytest.skip("an empty input is a request without one")
    base = layout(tmp_path)
    before = snapshot(tmp_path)
    node, results, storage_calls = order_node(agent, monkeypatch, tmp_path, base)
    node.process_order(41, metadata(**{field: value}))
    assert results == [(41, f"[Warn] Order refused by the node: its {NAMES[field]} is not a CID in canonical text")]
    assert storage_calls == []
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("strings, why", [
    ({"image": f"v3:{TREE}:{TRUSTEDZONE}:{COMPOSE}:{CHALLENGE}"},
     "its image metadata (metadata1) is not six fields of which the first is v3"),
    ({"image": f"v3:{TREE}:{TRUSTEDZONE}:{COMPOSE}:{CHALLENGE}:cert:x"},
     "its image metadata (metadata1) is not six fields of which the first is v3"),
    ({"code_metadata": CODE}, "its code metadata (metadata2) has no field 1"),
    ({"data_metadata": INPUT}, "its input metadata (metadata3) has no field 1"),
    ({"image": f"v2:{TREE}:{TRUSTEDZONE}:{COMPOSE}:{CHALLENGE}:cert"},
     "its image metadata (metadata1) is not six fields of which the first is v3"),
    ({"image": f"V3:{TREE}:{TRUSTEDZONE}:{COMPOSE}:{CHALLENGE}:cert"},
     "its image metadata (metadata1) is not six fields of which the first is v3"),
    ({"image": f":{TREE}:{TRUSTEDZONE}:{COMPOSE}:{CHALLENGE}:cert"},
     "its image metadata (metadata1) is not six fields of which the first is v3"),
], ids=["metadata1 of five fields", "metadata1 of seven fields", "metadata2 without a colon",
        "metadata3 without a colon", "six fields beginning v2", "six fields beginning V3", "six fields beginning empty"])
def test_an_order_of_another_shape_is_closed_with_a_refusal_and_nothing_is_fetched(
        agent, monkeypatch, tmp_path, strings, why):
    base = layout(tmp_path)
    before = snapshot(tmp_path)
    node, results, storage_calls = order_node(agent, monkeypatch, tmp_path, base)
    node.process_order(41, metadata(**strings))
    assert results == [(41, f"[Warn] Order refused by the node: {why}")]
    assert storage_calls == []
    assert snapshot(tmp_path) == before


def test_the_files_of_an_orders_folder(agent, monkeypatch, tmp_path):
    """The names of the files the agent writes in an order's folder."""
    import replay
    base = layout(tmp_path)
    for cid, text in ((COMPOSE, "services:\n  las:\n    image: localhost:5000/etny-las\n"), (CODE, "code"),
                      (INPUT, "input"), (CHALLENGE, "challenge")):
        (base / cid).write_text(text)
    node, results, storage_calls = order_node(agent, monkeypatch, tmp_path, base)
    node.swift_stream_service = SimpleNamespace(within=lambda deadline: contextlib.nullcontext(),
                                                delete_bucket=lambda name: (True, ""),
                                                create_bucket=lambda name: (True, ""),
                                                upload_file=lambda bucket, name, path: (True, ""),
                                                put_file_content=lambda bucket, name, content, data: (True, ""))
    node._EtnyPoXNode__advertised_record = lambda: None
    node.get_enclave_env_dictionary = lambda order_id, challenge, probe_first: {"ETNY_ORDER_ID": order_id}
    node._EtnyPoXNode__number_of_cpus = 8
    compose, refusal = compose_form.compose_values(
        b"services:\n  etny-trustedzone:\n    image: localhost:5000/etny-trustedzone\n"
        b"networks:\n  ethernity:\n    external: true\n")
    assert refusal is None
    order_id = 41
    node.build_prerequisites_v3(f"{TRUSTEDZONE}-v3", order_id, str(base / CODE), str(base / INPUT), compose,
                                "challenge")
    # The order's gas ledger (gas_ledger.OrderGasLedger) persists here.
    Path(utils.order_relay_ledger_path(node.orders_dir(), order_id)).write_text("{}")
    spooled = Path(replay.spooled_input_path(node.orders_dir(), order_id, 3))
    spooled.parent.mkdir(parents=True)
    spooled.write_bytes(b"ciphertext")
    folder = base / "orders" / str(order_id)
    assert sorted(os.listdir(folder)) == sorted(["docker-compose.yml", f"etny-order-{order_id}", "relay.json",
                                                 "replay"])
    assert node.order_docker_compose_file == os.path.join(str(base), "orders", str(order_id), "docker-compose.yml")
    assert not (folder / ".env").exists() and (folder / f"etny-order-{order_id}" / ".env").exists()


def fetching_node(agent, tmp_path, base):
    """(node, fetches): an EtnyPoXNode whose base path is `base` and whose
    Storage.download_many extracts each CID as a directory, appending it to
    the list returned."""
    fetches = []

    def download_many(hashes, kind, attempts, delay, **bounds):
        for cid in hashes:
            fetches.append(cid)
            (base / cid / "docker").mkdir(parents=True)
        return True

    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("request-cids")
    node.cache_config = SimpleNamespace(base_path=base)
    node.storage = SimpleNamespace(download_many=download_many)
    return node, fetches


@pytest.mark.parametrize("value", BAD, ids=BAD_IDS)
def test_fetch_image_tree_refuses_a_string_that_is_no_canonical_cid_and_touches_nothing(
        agent, monkeypatch, tmp_path, value):
    base = layout(tmp_path)
    # A directory the upper-case spelling of a CID names.
    (base / TREE.upper()).mkdir()
    before = snapshot(tmp_path)
    node, fetches = fetching_node(agent, tmp_path, base)
    monkeypatch.chdir(base)
    assert node._EtnyPoXNode__fetch_image_tree(value, attempts=1, delay=0) is False
    assert fetches == []
    assert snapshot(tmp_path) == before


def test_fetch_image_tree_removes_the_one_directory_its_checked_cid_names_and_no_other_entry(
        agent, monkeypatch, tmp_path):
    base = layout(tmp_path)
    (base / TREE / "docker").mkdir(parents=True)
    (base / TREE / "docker" / "left-by-another").write_text("")
    before = snapshot(tmp_path)
    node, fetches = fetching_node(agent, tmp_path, base)
    monkeypatch.chdir(base)
    assert node._EtnyPoXNode__fetch_image_tree(TREE, attempts=1, delay=0) is True
    assert fetches == [TREE]
    after = snapshot(tmp_path)
    inside = os.path.join("node", "bloxberg_testnet", TREE)
    marker = os.path.join("node", "bloxberg_testnet", utils.EXTRACTED_TREES_MARKER)
    base_entry = os.path.join("node", "bloxberg_testnet")
    untouched = {path: entry for path, entry in before.items()
                 if not path.startswith(inside) and path not in (marker, base_entry)}
    assert {path: after[path] for path in untouched} == untouched
    assert not (base / TREE / "docker" / "left-by-another").exists()
    assert utils.extracted_image_trees(str(base)) == [KEPT, TREE]


def test_fetch_image_tree_removes_a_file_at_the_trees_name_and_fetches_the_tree(agent, monkeypatch, tmp_path):
    base = layout(tmp_path)
    (base / TREE).write_text("a file where the tree goes")
    before = snapshot(tmp_path)
    node, fetches = fetching_node(agent, tmp_path, base)
    monkeypatch.chdir(base)
    assert node._EtnyPoXNode__fetch_image_tree(TREE, attempts=1, delay=0) is True
    assert fetches == [TREE] and (base / TREE / "docker").is_dir()
    after = snapshot(tmp_path)
    tree = os.path.join("node", "bloxberg_testnet", TREE)
    marker = os.path.join("node", "bloxberg_testnet", utils.EXTRACTED_TREES_MARKER)
    base_entry = os.path.join("node", "bloxberg_testnet")
    assert {path: entry for path, entry in after.items() if not path.startswith(tree) and path not in (marker, base_entry)} \
        == {path: entry for path, entry in before.items() if path != tree and path not in (marker, base_entry)}
    assert utils.extracted_image_trees(str(base)) == [KEPT, TREE]


def test_fetch_image_tree_whose_removal_raises_returns_false_and_fetches_nothing(agent, monkeypatch, tmp_path, caplog):
    base = layout(tmp_path)
    (base / TREE / "docker").mkdir(parents=True)
    before = snapshot(tmp_path)
    node, fetches = fetching_node(agent, tmp_path, base)
    monkeypatch.chdir(base)

    def refused(path):
        raise PermissionError(13, "Permission denied", path)

    monkeypatch.setattr(agent, "remove_tree", refused)
    assert node._EtnyPoXNode__fetch_image_tree(TREE, attempts=1, delay=0) is False
    assert fetches == [] and snapshot(tmp_path) == before
    assert f"The image tree {TREE} was not fetched" in caplog.text


def storage_of(tmp_path, base, calls):
    """A Storage on `base` whose Kubo, gateway and cache calls are appended
    to `calls`, not made."""
    s = Storage.__new__(Storage)
    s.logger = logging.getLogger("request-cids")
    s.target = str(base)
    s.gateway = "https://gw.example"
    s.connected = True
    s.client_connect_url = "/ip4/127.0.0.1/tcp/5001/http"
    s.api_base = "http://127.0.0.1:5001"
    s.cache = Recorder(calls)
    s.session = Recorder(calls)
    s._api_call = lambda *args, **kwargs: calls.append("_api_call")
    s.connect = lambda attempts=3: calls.append("connect")
    s.restart_ipfs_service = lambda: calls.append("restart_ipfs_service")
    s.ARTEFACT_GATEWAY_DELAY_SECONDS = 0
    return s


@pytest.mark.parametrize("function", ["download", "download_artefact", "download_many", "fetch_ipfs_content",
                                      "_download_through_kubo", "_download_from_local_ipfs"])
@pytest.mark.parametrize("value", BAD, ids=BAD_IDS)
def test_each_fetch_of_storage_refuses_a_string_that_is_no_canonical_cid(tmp_path, monkeypatch, function, value):
    base = layout(tmp_path)
    before = snapshot(tmp_path)
    calls = []
    s = storage_of(tmp_path, base, calls)
    monkeypatch.chdir(base)
    data = value
    if function == "download_many":
        assert s.download_many([CODE, data], FILE_KIND) is False
    else:
        arguments = {"download": (data, FILE_KIND), "download_artefact": (data, FILE_KIND)}.get(
            function, (data, os.path.join(str(base), data), FILE_KIND))
        with pytest.raises(ValueError, match="is not a CID in canonical text; nothing is fetched"):
            getattr(s, function)(*arguments)
    assert calls == []
    assert snapshot(tmp_path) == before
