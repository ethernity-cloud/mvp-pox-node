"""The reader of the JSON the agent takes from an image tree's manifests
(scone_image._manifest; certified_builds._document, which gives a depth of
its own), from an object of an enclave's bucket (an
integration test's capability time statements,
capability.parse_capability_time_etny), from the pin cache's file
(utils.ListCacheWithTimestamp, by `load`), from the answers of a CAS's
REST port (cas_resolver._fetch_identity) and of ipinfo.io
(utils.get_node_geo), each by `load_answer`, from a member's answer to
the node's record request (record_request.exchange, by `read_bounded` and
`loads`), and from the file of the orders whose outcome is not read yet
(verdicts.verdicts_of, by `loads`).

`loads` refuses a text whose arrays and objects nest deeper than
JSON_MAX_DEPTH, or the depth its caller gives, outside its strings, found by
one scan of the text before the parser runs. The scan reads the text's brackets, braces,
quotes and backslashes in their order, one character a step (_MARKS), and
holds the text, the match it reads and three values: the depth, whether it
stands inside a string, and the place of the character an escape covers.
Inside a string a backslash covers the next character, which is passed
over, and a quote no backslash covers ends the string; outside a string a
quote begins one, an opening bracket or brace raises the depth and a
closing one lowers it, and a backslash changes nothing (the parser refuses
the text there). The memory the scan takes does not grow with the text, and
its time grows with the text's length.

A text that nests deeper is refused before it is parsed.

The parse converts a number literal with json.loads's own conversions
(int() and float()) unless its caller gives hooks of its own: a member's
answer to the record request, a CAS's identity and a capability's time
statements are read with `whole_number` and `no_number`, so that no
literal of more than WHOLE_DIGITS_MAX digits and none with a fraction or
an exponent is converted.

Each text but the pin cache's file reaches `loads` bounded in bytes by its
caller: an image tree's manifest at most scone_image.MANIFEST_MAX_BYTES (1
MiB); a capability's time statements as read from their bucket up to
their object's bound (utils.CAPABILITY_TIME_OBJECT_MAX_BYTES, 1,024); a
CAS's answer at most cas_resolver.CAS_IDENTITY_MAX_BYTES (65,536)
within the resolver's probe time-out, and ipinfo.io's at most
utils.NODE_GEO_MAX_BYTES (16,384) within utils.NODE_GEO_SECONDS (10), each
read by load_answer; a member's answer at most
record_request.ANSWER_MAX_BYTES (4,096) within
record_request.EXCHANGE_SECONDS (20), read by read_bounded; the file of the
orders at most verdicts.FILE_MAX_BYTES (1 MiB)."""
import json
import re
import time
import urllib.request

# The deepest nesting of arrays and objects `loads` reads: 32. The deepest
# form the agent reads through it is an image index or manifest of a
# registry tree, 5 levels (the index, its list of manifests, a manifest's
# descriptor, its platform, the platform's list of features); 32 leaves a
# margin.
JSON_MAX_DEPTH = 32

# One character the scan reads: a bracket or a brace, opening or closing, a
# quote, or a backslash.
_MARKS = re.compile(r'[\[\]{}"\\]')


class NestedTooDeep(ValueError):
    """A JSON text whose arrays and objects nest deeper than JSON_MAX_DEPTH.
    A ValueError, as a text json does not read is, so that each caller
    gives it the refusal it gives such a text."""


# The most digits of an integer literal whole_number converts: 20, those of
# 2^64 - 1.
WHOLE_DIGITS_MAX = 20


def whole_number(literal):
    """The integer literal `literal` (its text, as json.loads hands it to
    parse_int) as an int where it holds at most WHOLE_DIGITS_MAX digits;
    None, the parse's null, for a longer one, which is not converted."""
    return int(literal) if len(literal) - literal.startswith('-') <= WHOLE_DIGITS_MAX else None


def no_number(literal):
    """None, the parse's null, for a number literal with a fraction or an
    exponent (json.loads's parse_float), which is not converted."""
    return None


def loads(raw, most=JSON_MAX_DEPTH, **hooks):
    """json.loads of `raw` (a str, or bytes decoded as json.loads decodes
    them) with json.loads's parse hooks `hooks` (parse_int, parse_float),
    where its arrays and objects nest at most `most` deep outside its
    strings (JSON_MAX_DEPTH by default); NestedTooDeep, raised before the
    parser runs, where they nest deeper. Raises what json.loads raises
    otherwise."""
    text = raw.decode(json.detect_encoding(raw), 'surrogatepass') if isinstance(raw, (bytes, bytearray)) else raw
    depth, in_string, covered = 0, False, -1
    for found in _MARKS.finditer(text):
        at = found.start()
        if at == covered:
            continue
        mark = text[at]
        if in_string:
            if mark == '\\':
                covered = at + 1
            elif mark == '"':
                in_string = False
        elif mark == '"':
            in_string = True
        elif mark == '[' or mark == '{':
            depth += 1
            if depth > most:
                raise NestedTooDeep(f"the JSON text nests deeper than {most} levels")
        elif mark == ']' or mark == '}':
            depth -= 1
    return json.loads(text, **hooks)


def load(stream):
    """loads of what `stream`, a file open for reading, reads."""
    return loads(stream.read())


# The most bytes one read of an answer's socket asks for (load_answer).
_ANSWER_PIECE_BYTES = 65536


def read_bounded(answer, url, most, seconds, begun):
    """The body of the open answer `answer` of `url`, read in pieces, each
    one read of its socket at most (read1): ValueError once more than
    `most` bytes came, at most `most` and one byte read; TimeoutError once
    `seconds` have passed since `begun` (time.monotonic()), with no further
    read."""
    body = bytearray()
    while True:
        if time.monotonic() - begun > seconds:
            raise TimeoutError(f"{url}: the answer was not read within {seconds} s")
        piece = answer.read1(min(_ANSWER_PIECE_BYTES, most + 1 - len(body)))
        if not piece:
            break
        body += piece
        if len(body) > most:
            raise ValueError(f"{url}: the answer holds more than {most} bytes")
    return bytes(body)


def load_answer(url, most, seconds, **hooks):
    """loads of the answer of `url` with the parse hooks `hooks`, asked with
    urllib.request.urlopen and the time-out `seconds`, read by read_bounded
    within `most` bytes and `seconds` from the request's start and handed to
    loads as the bytes that came. Each socket operation has the time-out the
    request was opened with, so the call ends at most `seconds` and one
    operation's time-out after it began. Raises what urlopen, the read and
    loads raise."""
    begun = time.monotonic()
    with urllib.request.urlopen(url, timeout=seconds) as answer:
        body = read_bounded(answer, url, most, seconds, begun)
    return loads(body, **hooks)
