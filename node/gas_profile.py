"""The node's gas profile: the gas of what an order of the node causes on its
wallet, for the tip of its offer (standing.offer_tip).

The one kind kept is PLACEMENT, the node's _placeOrder (the kind of its send
in the wallet's queue): an order's start, rows and result are repaid from
the order's chain fee, and the record, the heartbeat and the listing are
the operator's. Its figure is an exponential moving average of the gasUsed
of this node's status-1 placement receipts with weight GAS_PROFILE_ALPHA,
persisted per network in node/<network>/gas_profile.json as {placement:
{gas, samples}}; a file of other keys beside it is read for the placement
alone, and the next write holds it alone. A network's seed
(gas_profile_seed.json, {network: {placement: gas}}) is the first sample of
a file that holds none; a network without one starts empty, and its first
receipt fills it. Prices are never stored: the tip reads the reader's quote
live."""
import json
import os

from constants import GAS_PROFILE_ALPHA

PLACEMENT = 'placement'
KINDS = (PLACEMENT,)


def load_seed(path, network):
    """{kind: gas} for `network` from the seed file at `path`; {} without a
    file or an entry."""
    try:
        with open(path) as f:
            seeds = json.load(f)
    except (OSError, ValueError):
        return {}
    entry = seeds.get(network) or {}
    return {kind: int(entry.get(kind) or 0) for kind in KINDS}


class GasProfile:
    def __init__(self, path, entries):
        self.path = path
        self.entries = entries

    @classmethod
    def load(cls, path, seed):
        """The profile at `path` (missing or unreadable: empty), a kind it
        lacks seeded from `seed` ({kind: gas}): a non-zero seed is one
        sample, a zero or absent one no sample."""
        try:
            with open(path) as f:
                stored = json.load(f)
        except (OSError, ValueError):
            stored = {}
        if not isinstance(stored, dict):
            stored = {}
        entries = {}
        for kind in KINDS:
            held = stored.get(kind)
            if isinstance(held, dict) and int(held.get('samples') or 0) > 0:
                entries[kind] = {'gas': int(held['gas']), 'samples': int(held['samples'])}
                continue
            gas = int((seed or {}).get(kind) or 0)
            entries[kind] = {'gas': gas, 'samples': 1 if gas > 0 else 0}
        return cls(path, entries)

    def gas(self, kind=PLACEMENT):
        """The kind's average gas, 0 for an empty kind."""
        return self.entries[kind]['gas']

    def record(self, kind, receipt):
        """Folds a status-1 receipt's gasUsed into the kind's average
        (gas + GAS_PROFILE_ALPHA x (gasUsed - gas), truncated; the first sample
        is taken as it is) and writes the file. A receipt of another status
        or of a kind not kept is ignored. Returns whether the receipt was
        recorded."""
        if kind not in KINDS or receipt is None or int(receipt['status']) != 1:
            return False
        used = int(receipt['gasUsed'])
        entry = self.entries[kind]
        if entry['samples'] == 0:
            entry['gas'] = used
        else:
            entry['gas'] = int(entry['gas'] + GAS_PROFILE_ALPHA * (used - entry['gas']))
        entry['samples'] += 1
        self._write()
        return True

    def _write(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        temporary = f"{self.path}.tmp"
        with open(temporary, 'w') as f:
            json.dump(self.entries, f)
        os.replace(temporary, self.path)
