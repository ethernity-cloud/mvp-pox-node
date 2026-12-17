"""utils.passed_las_tag and tree_image_tag: the holder names
<repository>:tested-<trustedzone> and <repository>:<tree> the agent tags the
LAS of the trustedzone tree that passed this node's integration test and a
kept tree's images with (etny-node.py __keep_tested_las,
__pull_enclave_images)."""
from utils import passed_las_tag, tree_image_tag


def test_the_tested_tag_keeps_the_repository_and_names_the_trustedzone():
    assert passed_las_tag("localhost:5000/etny-las:latest", "etny-pynithy") == "localhost:5000/etny-las:tested-etny-pynithy"
    tree = "QmW1aAD9QQ3tGA9FPQSiPTKAfmyHZ1kwhr8tUWZKfKFobp"
    assert passed_las_tag(tree_image_tag("localhost:5000/etny-las:latest", tree), "ecld-pynithy-amoy") == \
        "localhost:5000/etny-las:tested-ecld-pynithy-amoy"
    assert tree_image_tag("localhost:5000/etny-securelock:latest", tree) == f"localhost:5000/etny-securelock:{tree}"
