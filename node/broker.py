"""The node agent's side of the reservation broker: the farm invitation the
agent joins on, the record of an invitation a broker refused and the
announcing nodes whose appointment the node accepts. Every function is pure over the values the agent reads
from its settings and its files; the agent sends what they decide."""
import json
import os
import re

ADDRESS_RE = re.compile(r'^0x[0-9a-fA-F]{40}$')
# What the key of every joinFarm of the node begins with, the farm after it.
JOIN_KEYS = 'joinFarm:'


# ------------------------------------------------------------------ the farm

def parse_farm_invite(value):
    """(farm, expires_at, signature) of a <NETWORK>_FARM_INVITE value
    '<farm>:<expiresAt>:<signature>' (farm-invite.json configString: the
    farm 0x hex, expiresAt decimal unix seconds, the signature 65 bytes 0x
    hex); None for any other shape."""
    parts = str(value or '').strip().split(':')
    if len(parts) != 3:
        return None
    farm, expires_at, signature = parts
    if not ADDRESS_RE.match(farm) or not re.match(r'^0x[0-9a-fA-F]{130}$', signature):
        return None
    try:
        expires_at = int(expires_at)
    except ValueError:
        return None
    if str(expires_at) != parts[1] or expires_at < 0:
        return None
    return farm.lower(), expires_at, signature


def appointing_nodes(value):
    """The announcing nodes of a <NETWORK>_APPOINT_ACCEPT value, each in
    lower case: the value split at commas, each entry without the white
    space at its ends, an empty entry passed over; the empty set for an
    empty value; None where an entry is not 0x and 40 hex digits."""
    found = set()
    for entry in str(value or '').split(','):
        entry = entry.strip()
        if not entry:
            continue
        if not ADDRESS_RE.match(entry):
            return None
        found.add(entry.lower())
    return found


def farm_join_refused(path, invite, broker_address):
    """Whether `path`, farm.json of the network's folder
    (CacheConfig.farm_refusal_filepath), records `invite` refused by
    `broker_address`: one a broker refused is never sent to it again."""
    try:
        with open(path) as f:
            record = json.load(f)
        return (str(record.get('invite')) == str(invite)
                and str(record.get('broker', '')).lower() == str(broker_address).lower())
    except (OSError, ValueError, AttributeError):
        return False


def record_farm_join_refused(path, invite, broker_address, refused):
    temporary = f"{path}.tmp"
    with open(temporary, 'w') as f:
        json.dump({'invite': str(invite), 'broker': str(broker_address), 'refused': str(refused)}, f)
    os.replace(temporary, path)
