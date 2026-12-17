"""utils.enclave_image_record, record_enclave_image_tree and tree_image_tag:
the record of the image trees whose enclave images docker keeps, with the
image ID the agent pulled for each reference a compose of the tree ran, read
back from any file under its name without raising. utils.network_keeps: what
a network folder keeps, read as the agent writes it, or an error where it
holds anything else."""
import json

import pytest

from utils import ENCLAVE_IMAGES_MARKER, enclave_image_record, network_keeps, record_enclave_image_tree, tree_image_tag

PY_TREE = "QmbmhTNmjQbQQRwMpdUZbbVvd3Q3u1qFSRjEYEsXYAKWxN"
JS_TREE = "QmNggKcVmmvH8AkrxjrCJmikee8XuxzKdTnwG8E9NxjJsS"
TEST_TREE = "QmT7h7TvJb9Ww4BnYSanmPWP2YrfHR9WDWMcEbNTfWedHE"
LAS = "localhost:5000/etny-las:latest"
SECURELOCK = "localhost:5000/etny-securelock:latest"
TRUSTEDZONE = "localhost:5000/etny-trustedzone:latest"
ID_1 = "sha256:" + "1" * 64
ID_2 = "sha256:" + "2" * 64
ID_3 = "sha256:" + "a" * 64


def write_marker(tmp_path, content):
    (tmp_path / ENCLAVE_IMAGES_MARKER).write_text(content if isinstance(content, str) else json.dumps(content))


def test_no_marker_means_no_trees(tmp_path):
    assert enclave_image_record(str(tmp_path)) == []


def test_the_last_run_tree_comes_first_and_the_oldest_beyond_keep_is_dropped_with_its_ids(tmp_path):
    assert record_enclave_image_tree(str(tmp_path), PY_TREE, 2, {LAS: ID_1}) == []
    assert record_enclave_image_tree(str(tmp_path), JS_TREE, 2, {LAS: ID_2}) == []
    assert enclave_image_record(str(tmp_path)) == [(JS_TREE, {LAS: ID_2}), (PY_TREE, {LAS: ID_1})]
    assert record_enclave_image_tree(str(tmp_path), PY_TREE, 2, {}) == []
    assert enclave_image_record(str(tmp_path)) == [(PY_TREE, {LAS: ID_1}), (JS_TREE, {LAS: ID_2})]
    assert record_enclave_image_tree(str(tmp_path), TEST_TREE, 2, {LAS: ID_3}) == [(JS_TREE, {LAS: ID_2})]
    assert enclave_image_record(str(tmp_path)) == [(TEST_TREE, {LAS: ID_3}), (PY_TREE, {LAS: ID_1})]
    assert json.loads((tmp_path / ENCLAVE_IMAGES_MARKER).read_text()) == [
        {"tree": TEST_TREE, "images": {LAS: ID_3}}, {"tree": PY_TREE, "images": {LAS: ID_1}}]


def test_the_entry_takes_the_pulled_ids_and_keeps_those_of_the_other_references(tmp_path):
    record_enclave_image_tree(str(tmp_path), PY_TREE, 5, {LAS: ID_1, SECURELOCK: ID_2})
    record_enclave_image_tree(str(tmp_path), PY_TREE, 5, {LAS: ID_3, TRUSTEDZONE: ID_1})
    assert enclave_image_record(str(tmp_path)) == [(PY_TREE, {LAS: ID_3, SECURELOCK: ID_2, TRUSTEDZONE: ID_1})]
    # A reference pulled without an ID read loses the one it held.
    record_enclave_image_tree(str(tmp_path), PY_TREE, 5, {SECURELOCK: None})
    assert enclave_image_record(str(tmp_path)) == [(PY_TREE, {LAS: ID_3, TRUSTEDZONE: ID_1})]
    # An order that pulled nothing leaves the IDs as they are.
    record_enclave_image_tree(str(tmp_path), JS_TREE, 5, {})
    record_enclave_image_tree(str(tmp_path), PY_TREE, 5, {})
    assert enclave_image_record(str(tmp_path)) == [(PY_TREE, {LAS: ID_3, TRUSTEDZONE: ID_1}), (JS_TREE, {})]


def test_the_record_holds_no_string_a_reader_of_hash_lists_takes_as_a_tree(tmp_path):
    record_enclave_image_tree(str(tmp_path), PY_TREE, 5, {})
    record_enclave_image_tree(str(tmp_path), JS_TREE, 5, {LAS: ID_1})
    text = (tmp_path / ENCLAVE_IMAGES_MARKER).read_text()
    entries = json.loads(text)
    assert text.startswith("[") and isinstance(entries, list) and len(entries) == 2
    assert not any(isinstance(entry, str) for entry in entries)


@pytest.mark.parametrize("marker", [[PY_TREE, JS_TREE], f"{PY_TREE}\n"], ids=["hash list", "bare hash"])
def test_a_record_of_an_earlier_agent_is_its_trees_with_no_ids(tmp_path, marker):
    write_marker(tmp_path, marker)
    trees = [PY_TREE, JS_TREE] if isinstance(marker, list) else [PY_TREE]
    assert enclave_image_record(str(tmp_path)) == [(tree, {}) for tree in trees]
    assert record_enclave_image_tree(str(tmp_path), TEST_TREE, 3, {LAS: ID_1}) == []
    assert enclave_image_record(str(tmp_path)) == [(TEST_TREE, {LAS: ID_1})] + [(tree, {}) for tree in trees]


@pytest.mark.parametrize("content", [
    "[not json", "  \n", "not a hash", '{"tree": "%s", "images": {}}' % PY_TREE, "5", '"%s"' % PY_TREE, "null",
    "true"], ids=["broken list", "blank", "text", "object", "number", "string", "null", "boolean"])
def test_a_record_that_is_no_list_counts_as_no_trees(tmp_path, content):
    write_marker(tmp_path, content)
    assert enclave_image_record(str(tmp_path)) == []


def test_a_record_that_is_not_utf8_counts_as_no_trees(tmp_path):
    (tmp_path / ENCLAVE_IMAGES_MARKER).write_bytes(b'["' + PY_TREE.encode() + b'", "\xff"]')
    assert enclave_image_record(str(tmp_path)) == []


def test_the_entries_of_another_shape_are_left_out(tmp_path):
    write_marker(tmp_path, [
        7,
        [PY_TREE, {LAS: ID_1}],
        {"images": {LAS: ID_1}},
        {"tree": PY_TREE, "images": [LAS, ID_1]},
        {"tree": PY_TREE, "images": ID_1},
        {"tree": PY_TREE, "images": None},
        {"tree": PY_TREE},
        {"tree": 7, "images": {LAS: ID_1}},
        {"tree": None, "images": {LAS: ID_1}},
        {"tree": [PY_TREE], "images": {LAS: ID_1}},
        {"tree": "", "images": {LAS: ID_1}},
        "",
        None,
        {"tree": JS_TREE, "images": {LAS: ID_2}},
        TEST_TREE,
    ])
    assert enclave_image_record(str(tmp_path)) == [(JS_TREE, {LAS: ID_2}), (TEST_TREE, {})]


def test_an_id_of_another_shape_is_left_out_and_its_tree_kept(tmp_path):
    write_marker(tmp_path, [{"tree": PY_TREE, "images": {
        LAS: ID_1,
        "empty": "",
        "two lines": f"{ID_1}\n{ID_2}",
        "line end": f"{ID_1}\n",
        "upper case": "sha256:" + "A" * 64,
        "63 digits": "sha256:" + "1" * 63,
        "65 digits": "sha256:" + "1" * 65,
        "no prefix": "1" * 64,
        "other prefix": "sha512:" + "1" * 64,
        "short id": "1" * 12,
        "number": 7,
        "null": None,
        "list": [ID_2],
    }}])
    assert enclave_image_record(str(tmp_path)) == [(PY_TREE, {LAS: ID_1})]


def test_a_tree_recorded_twice_is_read_where_it_comes_first(tmp_path):
    write_marker(tmp_path, [{"tree": PY_TREE, "images": {LAS: ID_1}}, {"tree": JS_TREE, "images": {}},
                            {"tree": PY_TREE, "images": {LAS: ID_2}}, PY_TREE])
    assert enclave_image_record(str(tmp_path)) == [(PY_TREE, {LAS: ID_1}), (JS_TREE, {})]


def test_the_tree_tag_replaces_the_images_tag_and_leaves_the_registry_port():
    assert tree_image_tag("localhost:5000/etny-las:latest", PY_TREE) == f"localhost:5000/etny-las:{PY_TREE}"
    assert tree_image_tag("etny-trustedzone:v3", JS_TREE) == f"etny-trustedzone:{JS_TREE}"


def test_a_network_folder_keeps_its_records_entries_and_its_tested_lases(tmp_path):
    assert network_keeps(str(tmp_path / "absent")) == ([], [])
    record_enclave_image_tree(str(tmp_path), PY_TREE, 5, {LAS: ID_1})
    record_enclave_image_tree(str(tmp_path), JS_TREE, 5, {})
    (tmp_path / "las-tested-etny-pynithy.id").write_text(json.dumps({"tree": PY_TREE, "id": ID_2}))
    (tmp_path / "las-tested-etny-pynithy.yml").write_text("  las:\n    image: localhost:5000/etny-las\n")
    (tmp_path / "las-tested-etny-nodenithy.id").write_text(json.dumps({"tree": JS_TREE, "id": ID_3}))
    (tmp_path / "las-tested-etny-pynithy-unsafe.id").write_text(json.dumps({"tree": TEST_TREE, "id": ID_1}))
    (tmp_path / "las-tested-etny-pynithy-unsafe.yml").write_text("")
    assert network_keeps(str(tmp_path)) == ([(JS_TREE, {}), (PY_TREE, {LAS: ID_1})],
                                            [("etny-nodenithy", JS_TREE, ID_3, None),
                                             ("etny-pynithy-unsafe", TEST_TREE, ID_1, None),
                                             ("etny-pynithy", PY_TREE, ID_2, LAS)])


@pytest.mark.parametrize("content, said", [
    ("[not json", "is no JSON"), (b'["\xff"]', "is not read as UTF-8"), ('["%s", ""]' % PY_TREE, "another shape")],
    ids=["no JSON", "no UTF-8", "an empty entry"])
def test_a_record_that_is_not_read_raises_naming_its_file(tmp_path, content, said):
    marker = tmp_path / ENCLAVE_IMAGES_MARKER
    marker.write_bytes(content if isinstance(content, bytes) else content.encode())
    with pytest.raises(ValueError) as raised:
        network_keeps(str(tmp_path))
    assert str(tmp_path) in str(raised.value) and said in str(raised.value)


def test_an_id_file_that_is_no_json_raises_naming_it(tmp_path):
    (tmp_path / "las-tested-etny-pynithy.id").write_bytes(b"\xff")
    with pytest.raises(ValueError, match="las-tested-etny-pynithy.id is no JSON"):
        network_keeps(str(tmp_path))


@pytest.mark.parametrize("marker", [[PY_TREE, JS_TREE], f"{PY_TREE}\n"], ids=["hash list", "bare hash"])
def test_a_network_folder_of_an_earlier_agent_keeps_its_trees(tmp_path, marker):
    write_marker(tmp_path, marker)
    trees = [PY_TREE, JS_TREE] if isinstance(marker, list) else [PY_TREE]
    assert network_keeps(str(tmp_path)) == ([(tree, {}) for tree in trees], [])


@pytest.mark.parametrize("name, content", [
    (ENCLAVE_IMAGES_MARKER, "[not json"), (ENCLAVE_IMAGES_MARKER, ""), (ENCLAVE_IMAGES_MARKER, '{"tree": "x"}'),
    (ENCLAVE_IMAGES_MARKER, json.dumps([7])), (ENCLAVE_IMAGES_MARKER, json.dumps([{"tree": PY_TREE, "images": []}])),
    (ENCLAVE_IMAGES_MARKER, json.dumps([{"tree": PY_TREE, "images": {LAS: "sha256:" + "A" * 64}}])),
    ("las-tested-etny-pynithy.id", "{}"), ("las-tested-etny-pynithy.id", json.dumps({"tree": PY_TREE, "id": "x"})),
], ids=["record no JSON", "record empty", "record no list", "an entry that is no tree", "images no object",
        "an ID of another shape", "ID file empty object", "ID file of another ID"])
def test_a_network_folder_that_holds_what_the_agent_does_not_write_is_not_read(tmp_path, name, content):
    (tmp_path / name).write_text(content)
    with pytest.raises(ValueError):
        network_keeps(str(tmp_path))


def test_a_network_folder_that_is_no_directory_is_not_read(tmp_path):
    (tmp_path / "folder").write_text("")
    with pytest.raises(OSError):
        network_keeps(str(tmp_path / "folder"))
