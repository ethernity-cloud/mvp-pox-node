"""A whole hand-off on the suite's stand-ins, a reservation broker at the
orders' data owner: a predecessor in its own window (order_windows.Windows,
order_run.Run) ends by a clean transfer (41) and by a forced one (42) at
session-rows.json times.forcedVector's blocks, 31 s a block, each result
mined below toBlock, each row on the chain once and in its order; its
successor (rows_net's order) placed by the broker while the node idles
(placement.Placement with others) is run, its start sent once, three
replays (order_rows.Replays and Files): one staged and answered, one nobody
serves answered by a row that acks 2^63 + p, one the predecessor answers
before its session closes; its own inputs behind them; the agent's process
ended and started again between a replay's staging and its ack, the run's
file read back, no object staged twice and each row on the chain once and in
its order; a successor of a predecessor that never started reads nothing of
rows and stages nothing."""
import logging
from types import SimpleNamespace

from eth_abi import encode
from eth_account import Account
from web3 import Web3

import order_rows
import placement
import pox20
import sends
import utils
from litvm_spec import spec_json
from rows_net import ABIS, NO_WINDOW, ORDER, POX, TASK_WALLET, ACCOUNT, Net, input_row, output_row

LOG = logging.getLogger("test-handoff-whole")
PREDECESSOR = 6
# A key of the tests alone: the signer of the trustedzone's transaction.txt.
SIGNER = Account.from_key("0x" + "5a" * 32)
VECTOR = spec_json("session-rows.json")["times"]["forcedVector"]
EXAMPLES = spec_json("result-v5.json")["examples"]


def window(predecessor, first, last):
    return dict(NO_WINDOW, predecessor=predecessor, successorPlaced=True, successor=ORDER + 1, fromBlock=first,
                toBlock=last)


def transaction_text(result):
    """transaction.txt of the result string `result` for ORDER on rows_net's
    PoX and chain: one legacy transaction calling _addResultToOrder(ORDER,
    result), signed by SIGNER."""
    data = utils.ADD_RESULT_SELECTOR + encode(["uint256", "string"], [ORDER, result])
    signed = SIGNER.sign_transaction({"nonce": 0, "gasPrice": 10**9, "gas": 400000, "value": 0, "chainId": 31337,
                                      "to": Web3.to_checksum_address(POX), "data": "0x" + data.hex()})
    return Web3.to_hex(signed.raw_transaction).encode()


def predecessor(folder):
    """rows_net's order as a predecessor with its own window to
    VECTOR's toBlock, 31 s a block, the head at 1100."""
    net = Net(folder, windows=True)
    net.chain.block_seconds = VECTOR["blockSeconds"]
    net.order_end = net.chain.time_of(3000)
    net.reserve(own=lambda block: window(ORDER, 1110, VECTOR["toBlock"]))
    net.run = net.run_of()
    net.chain.head = 1100
    return net


def ticks(net, count):
    """`count` ticks of 5 s, a block every 31 s."""
    for _ in range(count):
        before = net.clock.t
        net.tick()
        if int(net.clock.t // VECTOR["blockSeconds"]) > int(before // VECTOR["blockSeconds"]):
            net.chain.mine()


def end_at(net, head, example):
    """The trustedzone's end written at `head`, once the rows staged landed
    (the blocks between them made with nothing in them): transaction.call
    covering the rows staged, its transaction.txt the result of
    `example`."""
    while net.session.view(None, net.chain.head)["outputs"] < len(net.signed):
        ticks(net, 1)
    net.chain.mine(blocks=head - net.chain.head, take=False)
    ticks(net, 1)
    net.finish(len(net.signed))
    net.store.objects["transaction.txt"] = transaction_text(EXAMPLES[example]["result"])


def rows_once_in_order(net):
    positions = [net.signed[bytes(net.decoded(t)["row"])] for t in net.sent("addOutput")]
    return positions == list(range(len(net.signed)))


def test_a_predecessor_ends_by_a_clean_transfer_in_its_own_window_its_result_mined_below_to_block(tmp_path):
    net = predecessor(tmp_path)
    net.stage(0)
    ticks(net, 12)
    net.stage(1)
    end_at(net, 1250, "transferred")
    while net.result_block is None and net.chain.head < VECTOR["toBlock"] + 10:
        ticks(net, 1)
    assert net.result_block is not None and net.result_block < VECTOR["toBlock"]
    assert net.run.state["result"]["code"] == 41 and rows_once_in_order(net)
    assert [t["status"] for t in net.chain.mined if t["name"] == "_addResultToOrderV2"] == [1]


def test_a_predecessor_ends_by_a_forced_transfer_at_the_vectors_block_its_result_mined_below_to_block(tmp_path):
    net = predecessor(tmp_path)
    net.stage(0)
    ticks(net, 12)
    net.stage(1)
    end_at(net, VECTOR["controlAtHead"], "forced")
    while net.result_block is None and net.chain.head < VECTOR["toBlock"] + 10:
        ticks(net, 1)
    assert net.result_block is not None and net.result_block < VECTOR["toBlock"]
    assert net.run.state["result"]["code"] == 42 and rows_once_in_order(net)


def broker_placement(net, folder, runs):
    """The node's placement on the net's chain where others place on its
    offer, its run recording (order, the head) and returning."""
    slot = SimpleNamespace(take=lambda: True, free=lambda: None)
    return placement.Placement(ACCOUNT.address, net.client, sends.Sender(net.queue, net.network),
                               pox20.bind(net.w3, POX, ABIS["pox"]),
                               placement.PlacementFile(folder / "placement.json", POX), LOG, 86400, 9000,
                               lambda: None, lambda t: None, lambda metadata1: None, None, None, None, slot,
                               lambda order_id, strings: runs.append((order_id, net.chain.head)), others=lambda: True)


def test_a_successor_placed_while_the_node_idles_stages_its_replays_and_answers_them_across_a_restart(tmp_path):
    net = Net(tmp_path, windows=True)
    queue_file = str(tmp_path / "sends_31337.json")
    net.queue.take_up(queue_file)
    net.reserve(succeeded=lambda block: window(PREDECESSOR, 5000, 5100))
    net.session.start_block = None
    net.predecessor(PREDECESSOR, 800)
    replays = [b"the predecessor's message 0", b"r" * 300_000, b"the predecessor's message 2"]
    net.node.file(replays[0])
    for position, data in enumerate(replays):
        net.add_input(input_row(position, data, order=PREDECESSOR), block=900 + position, order=PREDECESSOR)
    own = [b"an own message 0", b"an own message 1"]
    for data in own:
        net.node.file(data)
    # The broker's placement of ORDER on the node's offer, and its request's
    # strings in the block of its stamp.
    placed = []
    net.chain.answer(POX, "ordersOfNode", lambda args, block: {
        "liveOrders": int(bool(placed) and block >= placed[0]), "found": bool(placed) and block >= placed[0],
        "lastOrderId": ORDER})
    net.chain.answer(POX, "getDORequestStamp", lambda args, block: {
        "cpuCores": 1, "ramMemoryGB": 1, "storageGB": 1, "bandwidthMbps": 1, "durationSec": 3600, "instances": 1,
        "createdAt": net.chain.time_of(990), "createdBlock": 990, "seedStamp": b"\x00" * 22, "status": 1})
    net.chain.emit(POX, "DORequestData", 990, doRequestId=3, metadata1="v3:tree:tz:compose:challenge:cert",
                   metadata2="v3:code", metadata3="v4s:input", metadata4="")
    runs = []
    look = broker_placement(net, tmp_path, runs)
    look.tick()
    net.chain.mine()
    assert runs == []
    placed.append(net.chain.head + 1)
    placed_at = net.chain.time_of(placed[0])
    net.chain.mine()
    look.tick()
    look.tick()
    assert [order for order, _ in runs] == [ORDER] and net.chain.time_of(runs[0][1]) - placed_at < 900
    # The successor's run: its start, and its replay of position 0 staged.
    net.store.objects["session.wallet.proof"] = f"v1:{ORDER}:{TASK_WALLET}:{'ab' * 32}".encode()
    for _ in range(4):
        net.tick(mine=True)
    assert len(net.sent("start")) == 1 and net.store.objects["session.replay.0"] == replays[0]
    # The process ends and starts again before the replay's ack.
    net.queue._keep_file()
    state = net.restart(queue_file)
    assert state["start"]["wallet"] == TASK_WALLET and state["sends"] == [f"start:{ORDER}"]
    for data in own:
        net.add_input(input_row(len(net.session.inputs), data), block=net.chain.head)
    for _ in range(3):
        net.tick(mine=True)
    assert [name for name in net.node.puts if name.startswith("session.input.")] == []
    # The trustedzone answers the replay of position 0, gives that of
    # position 1 the notice 54, and the predecessor answers its input 2.
    net.add_output(output_row(2), net.chain.head, order=PREDECESSOR)
    net.stage(0, ack=order_rows.REPLAY_ACK_BASE, data=b"the answer to the replay of position 0")
    net.stage(1, ack=order_rows.REPLAY_ACK_BASE + 1)
    for _ in range(4):
        net.tick(mine=True)
    files = net.run.rows.files
    assert sorted(files.replay_done) == [0, 1, 2]
    assert sorted(name for name in net.node.puts if name.startswith("session.input.")) == sorted(
        order_rows.input_name(input_row(0, d)) for d in own)
    net.stage(2, ack=0)
    net.stage(3, ack=1)
    for _ in range(4):
        net.tick(mine=True)
    assert rows_once_in_order(net) and len(net.session.outputs) == 4
    assert len(net.node.puts) == len(set(net.node.puts))
    assert net.node.puts.count("session.replay.0") == 1 and "session.replay.1" not in net.store.objects


def test_a_successor_of_a_predecessor_that_never_started_reads_nothing_of_rows_and_stages_nothing(tmp_path):
    net = Net(tmp_path, windows=True)
    net.reserve(succeeded=lambda block: window(PREDECESSOR, 5000, 5100))
    net.predecessor(PREDECESSOR, None)
    for _ in range(5):
        net.tick(mine=True)
    topic = "0x" + PREDECESSOR.to_bytes(32, "big").hex()
    assert not [params for method, params in net.chain.requests
                if method == "eth_getLogs" and topic in params[0]["topics"]]
    assert not [name for name in net.store.objects if name.startswith("session.replay.")]
    assert net.run.rows.replays is not None and net.run.rows.replays.named == {}
