"""The reader of the JSON the agent takes from an image tree's manifests
(scone_image._manifest), from objects of an enclave's bucket (an order's
session output's commits, etny-node.py __session_staged_outputs; an
order's staged authorization, gas_ledger.parse_authorization; an
integration test's capability time statements,
capability.parse_capability_time_etny), and from the answers of a CAS's
REST port (cas_resolver._fetch_identity) and of ipinfo.io
(utils.get_node_geo).

`loads` refuses a text whose arrays and objects nest deeper than
JSON_MAX_DEPTH outside its strings, found by one scan of the text before
the parser runs. The scan reads the text's brackets, braces,
quotes and backslashes in their order, one character a step (_MARKS), and
holds the text, the match it reads and three values: the depth, whether it
stands inside a string, and the place of the character an escape covers.
Inside a string a backslash covers the next character, which is passed
over, and a quote no backslash covers ends the string; outside a string a
quote begins one, an opening bracket or brace raises the depth and a
closing one lowers it, and a backslash changes nothing (the parser refuses
the text there). The memory the scan takes does not grow with the text, and
its time grows with the text's length."""
import json
import re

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


def loads(raw):
    """json.loads of `raw` (a str, or bytes decoded as json.loads decodes
    them) where its arrays and objects nest at most JSON_MAX_DEPTH deep
    outside its strings; NestedTooDeep, raised before the parser runs,
    where they nest deeper. Raises what json.loads raises otherwise."""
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
            if depth > JSON_MAX_DEPTH:
                raise NestedTooDeep(f"the JSON text nests deeper than {JSON_MAX_DEPTH} levels")
        elif mark == ']' or mark == '}':
            depth -= 1
    return json.loads(text)
