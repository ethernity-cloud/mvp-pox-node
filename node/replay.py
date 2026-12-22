"""The successor's spool of its predecessor's inputs on the node agent:
where a fetched input's ciphertext is kept, and the check of its bytes
against the digest its row names."""
import hashlib
import os


def spooled_input_path(orders_dir, order_id, seq):
    """Where the successor keeps the predecessor's input ciphertext `seq`:
    orders/<id>/replay/<seq>."""
    return os.path.join(str(orders_dir), str(order_id), 'replay', str(seq))


# The most bytes digest_matches reads from a file at a time.
DIGEST_READ_BYTES = 1 << 20


def digest_matches(path, sha_hex):
    """Whether the SHA-256 of the bytes of the file `path`, read
    DIGEST_READ_BYTES at a time, is the hex digest `sha_hex` (any case)."""
    digest = hashlib.sha256()
    with open(path, 'rb') as fh:
        for block in iter(lambda: fh.read(DIGEST_READ_BYTES), b''):
            digest.update(block)
    return digest.hexdigest() == str(sha_hex).lower()
