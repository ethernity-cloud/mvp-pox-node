"""The memory and storage an offer states on a network with PoX 2.0 matching
(MATCHING-DESIGN.md 7.4; the owner's decisions of 2026-11-23): the host's
total less the larger of a reserve and what is in use.

- memory: total - max(reserve, in use) = min(total - reserve, MemAvailable),
  the kernel's estimate of what can be allocated without swapping;
- storage: total - max(reserve, used) = min(total - reserve, free) on the
  filesystem the tasks are staged on.

The memory figure bounds the enclave sizes the node's memory probe runs at
(probe_run.sizes_to_try)."""
from collections import namedtuple

GIB = 2**30
# The PoX bounds an offer's memory and storage to 1..255 GB.
OFFER_RESOURCE_MAX = 255

# What the offer states, in whole GiB.
Shape = namedtuple('Shape', 'memory_gib storage_gib')


def memory_gib(total_bytes, available_bytes, reserve_gib):
    """min(total - reserve, MemAvailable) in whole GiB, at least 0."""
    return max(0, min(int(total_bytes) - int(reserve_gib) * GIB, int(available_bytes)) // GIB)


def storage_gib(total_bytes, free_bytes, reserve_gib):
    """min(total - reserve, free) in whole GiB, at least 0."""
    return max(0, min(int(total_bytes) - int(reserve_gib) * GIB, int(free_bytes)) // GIB)


def offer_shape(total_memory, available_memory, memory_reserve_gib, total_storage, free_storage,
                storage_reserve_gib):
    """The Shape an offer states, each figure at most 255."""
    return Shape(min(OFFER_RESOURCE_MAX, memory_gib(total_memory, available_memory, memory_reserve_gib)),
                 min(OFFER_RESOURCE_MAX, storage_gib(total_storage, free_storage, storage_reserve_gib)))
