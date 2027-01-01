"""The compose of an order or of an integration test as the agent reads it.

compose_values is the one function over a compose's bytes: it reads them
with the agent's own reader (no YAML library), holds what it read to the
form, and answers the values the agent takes from the compose, or the rule
that refuses it. order_values puts together what an order's file is written
from: the etny-securelock of the request's compose, and the etny-trustedzone
and the las of the compose of the certified build its image tree holds.
compose_file_text writes a docker-compose.yml from such values, each service
with the device nodes of the host that service_devices gives it and none of
them privileged, whatever the compose holds of either, and the memory
probe's with EDMM off and the memory limit of its size, which no compose of
the form holds. The cases of
node/tests/compose_form_cases.json give the answer of compose_values: for
each rule cases it is the first rule to refuse; for each of the 14 rules
that refuse at a line, pairs of a case refused at a line and a case the
function takes that differ in that line alone (neighbours); and values at
each bound of a pattern, one past it and of characters outside a pattern's
classes (value_cases).

The reader. A compose is at most COMPOSE_MAX_BYTES bytes, COMPOSE_MAX_LINES
lines and COMPOSE_LINE_MAX_BYTES bytes a line (its line end left out); its
bytes are printable ASCII (0x20 to 0x7E) and line feeds, a carriage return
standing only directly before a line feed; no line ends in a space. A line
is blank, a comment (`#` its first character after the indentation), or,
after an indentation of spaces, one of `<key>:`, `<key>: <value>`,
`- <value>` and `- <key>: <value>`, a value followed by an optional comment
(one or more spaces and `#` to the line's end). A key is a word of letters,
digits, `_`, `.` and `-` that begins with a letter or a digit, at most 64
characters. A value is a plain text, a double-quoted text without `"` or
`\\`, a single-quoted text without `'`, or a flow list `[ "a", "b" ]` of
double-quoted texts. A plain text begins with a letter, a digit, `_`, `.`,
`/`, or `-` followed by a character other than a space; it holds no colon
followed by a space and does not end in a colon. A `$` stands only in the
text DOLLAR_TEXT. A line `---` or `...` is a document marker. Nesting is by
indentation: the entries of one mapping, or the items of one list, share one
indentation; a mapping's entries stand deeper than its key, a list's dashes
at its key's indentation or deeper, the entries of a list item's mapping
two deeper than its dash; a key with no value has a mapping or a list below
it; a key stands once in its mapping.

The form. The top level holds `services` and `networks` and may hold
`version` (digits and dots), no other key; `networks` is the one network
`ethernity` with `external: true`. The services are etny-trustedzone, which
every compose has, and may be etny-securelock and las; no other. A service
holds only the keys of its kind, each at most once (FORM_KEYS):
container_name its own name; privileged `true`; image, which every service
has, its image under localhost:5000 (SERVICE_IMAGES); restart `on-failure`,
for las also `unless-stopped` (written with RESTART_POLICY); networks the
one item `ethernity`; devices the one item DEVICE. The las service:
entrypoint and command, each a text; ports the one item LAS_PORT; a
healthcheck of exactly LAS_HEALTHCHECK. The enclaves: entrypoint the empty
text; command a list of 1 to COMMAND_MAX_WORDS words over COMMAND_WORD,
written as a flow list or a block list; environment a block list of entries
NAME=value, each name one of ENVIRONMENT_VALUES and at most once, its value
of that name's pattern; depends_on the one item `las`, where the compose has
a las service.

The values the agent takes (ComposeValues): which services the compose has;
for each, whether it has devices, which no file of the agent follows
(service_devices); for las, whether it has ports and a healthcheck; for an
enclave, whether it has its empty entrypoint, its command words, its
environment entries in their order, and whether it depends on las."""

import re
from collections import OrderedDict, namedtuple

COMPOSE_MAX_BYTES = 16384
COMPOSE_MAX_LINES = 400
COMPOSE_LINE_MAX_BYTES = 512
# The one text of a compose that holds a `$`: the SDKs' SCONE_QUEUES value,
# which docker-compose fills from its environment.
DOLLAR_TEXT = '${ETNY_SCONE_QUEUES:-4}'

# The services of the form, in the order the agent writes them, and the image
# each runs.
LAS = 'las'
SECURELOCK = 'etny-securelock'
TRUSTEDZONE = 'etny-trustedzone'
SERVICES = (LAS, SECURELOCK, TRUSTEDZONE)
SERVICE_IMAGES = {LAS: 'localhost:5000/etny-las', SECURELOCK: 'localhost:5000/etny-securelock',
                  TRUSTEDZONE: 'localhost:5000/etny-trustedzone'}
# The reference the agent pulls, tags and runs for each service: its image
# with the tag docker reads for a name that gives none.
IMAGE_REFERENCES = {name: f'{image}:latest' for name, image in SERVICE_IMAGES.items()}
# The keys a service of each kind may hold.
FORM_KEYS = {
    LAS: ('container_name', 'privileged', 'image', 'entrypoint', 'command', 'restart', 'networks', 'devices',
          'ports', 'healthcheck'),
    SECURELOCK: ('container_name', 'privileged', 'image', 'entrypoint', 'command', 'environment', 'restart',
                 'networks', 'devices', 'depends_on'),
}
FORM_KEYS[TRUSTEDZONE] = FORM_KEYS[SECURELOCK]
RESTART_VALUES = {LAS: ('on-failure', 'unless-stopped'), SECURELOCK: ('on-failure',), TRUSTEDZONE: ('on-failure',)}
DEVICE = '/dev/sgx_enclave:/dev/sgx_enclave'
LAS_PORT = {'target': '18766', 'published': '18766', 'protocol': 'tcp', 'mode': 'host'}
LAS_HEALTHCHECK_TEST = ['CMD', 'bash', '-c', 'echo > /dev/tcp/127.0.0.1/18766']
LAS_HEALTHCHECK = {'interval': '5s', 'timeout': '3s', 'retries': '5'}
COMMAND_MAX_WORDS = 16
COMMAND_WORD = re.compile(r'[A-Za-z0-9_./=:-]{1,255}')
# A word of the environment values that take no pattern of their own.
_WORD = r'[A-Za-z0-9/._-]{1,255}'
_HOST = r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*'
# A CAS address: a host name or an IPv4 address, with a port or none, at
# most 253 characters.
CAS_ADDRESS = re.compile(rf'(?=.{{1,253}}$){_HOST}(?::[0-9]{{1,5}})?')
# The longest session name the SDKs publish, in characters: the securelock's
# session <project>-SECURELOCK-V3-<network tag>-<version>, every '-' and '/'
# written '_' (ethernity-cloud-sdk-js nodenithy/build.mjs and pynithy/build.mjs
# ENCLAVE_NAME_SECURELOCK; ethernity-cloud-sdk-py commands/pynithy/build.py
# SECURELOCK_SESSION; branches main and pox-1.0), is 121 + 15 + 29 + 1 + 21 =
# 187: a project name of at most 121 characters of [0-9A-Za-z._-]
# (PROJECT_NAME_RULE of init.js and init.py), "-SECURELOCK-V3-", the longest
# network tag, bloxberg_testnet_pox10_unsafe (pox-1.0: cas/config.js
# sessionTag, enums.py SESSION_TAGS), '-', and a version of at most 21 digits:
# the JS SDK writes the build count with String(), whose text of a number
# below 10**21 is its decimal digits (build.js bumpVersion), and the Python
# SDK the count of builds since 0 (build.py), which has 22 digits only after
# 10**21 builds.
SESSION_NAME_MAX = 187
# A heap or a stack size: the JS SDK's rule of a heap,
# /^(\d+)([KMG])?$/i over the value trimmed (ethernity-cloud-sdk-js
# nodenithy/nodeFlags.js heapBytes), which writes ECLD_MEMORY_TO_ALLOCATE
# (default 1024M) as SCONE_HEAP; the Python SDK writes <n>G for 1 to 127 or
# <n>M for 128 to 131071 (ethernity-cloud-sdk-py commands/pynithy/build.py),
# within it.
# The SDKs' rule states no bound of the digits; the form's 13 is a chosen
# value. A value with white space around it is refused: the form trims
# nothing.
SIZE = re.compile(r'[0-9]{1,13}[KMGkmg]?')
# The environment names of the enclaves and the pattern of each one's value:
# a CAS address, a session name of up to SESSION_NAME_MAX characters followed
# by /application, a size (SIZE), the SDKs' queue count or a number, a word.
ENVIRONMENT_VALUES = OrderedDict([
    ('SCONE_CAS_ADDR', CAS_ADDRESS),
    ('SCONE_LAS_ADDR', re.compile(_WORD)),
    ('SCONE_CONFIG_ID', re.compile(rf'[-.0-9A-Za-z_]{{1,{SESSION_NAME_MAX}}}/application')),
    ('SCONE_HEAP', SIZE),
    ('SCONE_STACK', SIZE),
    ('SCONE_QUEUES', re.compile(re.escape(DOLLAR_TEXT) + r'|[1-9][0-9]{0,2}')),
    ('SCONE_LOG', re.compile(_WORD)),
    ('SCONE_ALLOW_DLOPEN', re.compile(_WORD)),
    ('SCONE_EXTENSIONS_PATH', re.compile(_WORD)),
    ('SCONE_ALPINE', re.compile(_WORD)),
    ('SCONE_DEBUG', re.compile(_WORD)),
    ('SCONE_VERSION', re.compile(_WORD)),
    ('SCONE_FORK', re.compile(_WORD)),
    ('SCONE_MPROTECT', re.compile(_WORD)),
])
VERSION = re.compile(r'[0-9]{1,3}(?:\.[0-9]{1,3}){0,2}')

# Each rule of the reader and of the form, and the text of its refusal, which
# holds no ':' (the order's result is colon-separated).
RULES = OrderedDict([
    ('size', f"it is longer than {COMPOSE_MAX_BYTES} bytes"),
    ('lines', f"it holds more than {COMPOSE_MAX_LINES} lines"),
    ('line-length', f"a line is longer than {COMPOSE_LINE_MAX_BYTES} bytes"),
    ('byte', "a byte is no printable ASCII character or line feed"),
    ('carriage-return', "a carriage return stands elsewhere than directly before a line feed"),
    ('dollar', "a dollar sign stands outside the one text the form admits"),
    ('trailing-space', "a line ends in a space"),
    ('document-marker', "a line is a document marker"),
    ('line-form', "a line is no blank line, comment, key, key and value or list item"),
    ('plain-value', "a plain value begins with a character the form does not admit or holds a colon before a "
                    "space or at its end"),
    ('double-quoted', "a double-quoted value holds a backslash or is not closed before the line's end or its "
                      "comment"),
    ('single-quoted', "a single-quoted value holds a quote or is not closed before the line's end or its "
                      "comment"),
    ('flow-list', "a flow list is not a list of double-quoted texts"),
    ('indentation', "a line is not indented as its place among the mappings and lists asks"),
    ('empty-value', "a key has no value"),
    ('duplicate-key', "a key stands twice in one mapping"),
    ('top-level-key', "a top-level key is other than version, services and networks"),
    ('version', "its version is not digits and dots"),
    ('services', "it has no mapping of services"),
    ('networks', "its networks are not the one external network ethernity"),
    ('service-name', "a service is other than las, etny-securelock and etny-trustedzone"),
    ('trustedzone', "it has no etny-trustedzone service"),
    ('service-mapping', "a service is no mapping"),
    ('service-key', "a service holds a key the form does not hold for it"),
    ('container-name', "a container name is not its service's name"),
    ('privileged', "a privileged value is not true"),
    ('image', "a service's image is not its image under localhost 5000"),
    ('restart', "a restart policy is not one the form holds for its service"),
    ('service-networks', "a service's networks are not the one network ethernity"),
    ('devices', "a service's devices are not the one SGX enclave device"),
    ('las-text', "an entrypoint or command of las is not a text"),
    ('ports', "the ports of las are not its one published port"),
    ('healthcheck', "the healthcheck of las is not the form's"),
    ('entrypoint', "an enclave's entrypoint is not the empty text"),
    ('command', f"an enclave's command is not a list of 1 to {COMMAND_MAX_WORDS} words of the form"),
    ('environment', "an enclave's environment is not a list of entries of the form's names, each at most once"),
    ('environment-value', "an environment value is not of its name's pattern"),
    ('depends-on', "an enclave depends on another than the compose's las"),
])

ServiceValues = namedtuple('ServiceValues', 'devices ports healthcheck entrypoint command environment depends_on')
# services: OrderedDict {service name: ServiceValues} in the order of SERVICES.
ComposeValues = namedtuple('ComposeValues', 'services')
# rule: a key of RULES; line: the number of the line it refuses, 0 for the
# compose as a whole.
ComposeRefusal = namedtuple('ComposeRefusal', 'rule line')


def refusal_text(refusal, field="its compose (metadata1 field 3)"):
    """The text of the refusal `refusal` (ComposeRefusal): `field`, the
    compose's field in an order's result by default, and its rule's text,
    with no ':'."""
    return f"{field} is not in the form ({RULES[refusal.rule]})"


class _Refused(Exception):
    def __init__(self, rule, line=0):
        super().__init__(rule)
        self.rule, self.line = rule, line


class _Text:
    """A scalar value: its text and how it was written (plain, double,
    single)."""

    def __init__(self, text, kind):
        self.text, self.kind = text, kind


class _Flow:
    """A flow list: the texts of its items."""

    def __init__(self, items):
        self.items = items


class _Mapping:
    def __init__(self, indent):
        self.indent = indent
        self.entries = OrderedDict()


class _Sequence:
    def __init__(self, indent):
        self.indent = indent
        self.items = []


_KEY = re.compile(r'([A-Za-z0-9][A-Za-z0-9_.-]{0,63}):(?=$| )')
_COMMENT = re.compile(r' +#')
_FLOW = re.compile(r'\[ *("[^"\\]*"(?: *, *"[^"\\]*")*) *\]')
_PLAIN_FIRST = re.compile(r'[A-Za-z0-9_./]|-[^ ]')


def _comment_only(tail):
    """Whether `tail`, what follows a value on its line, is empty or a
    comment."""
    return tail == '' or _COMMENT.match(tail) is not None


def _value(text, number):
    """The value written as `text` on line `number`: _Text or _Flow."""
    first = text[0]
    if first == '"':
        end = text.find('"', 1)
        if end < 0 or '\\' in text[1:end] or not _comment_only(text[end + 1:]):
            raise _Refused('double-quoted', number)
        return _Text(text[1:end], 'double')
    if first == "'":
        end = text.find("'", 1)
        if end < 0 or not _comment_only(text[end + 1:]):
            raise _Refused('single-quoted', number)
        return _Text(text[1:end], 'single')
    if first == '[':
        comment = _COMMENT.search(text)
        found = _FLOW.fullmatch(text[:comment.start()] if comment else text)
        if found is None:
            raise _Refused('flow-list', number)
        return _Flow(re.findall(r'"([^"\\]*)"', found.group(1)))
    comment = _COMMENT.search(text)
    plain = text[:comment.start()] if comment else text
    if _PLAIN_FIRST.match(plain) is None or ': ' in plain or plain.endswith(':'):
        raise _Refused('plain-value', number)
    return _Text(plain, 'plain')


def _token(line, number):
    """None for a blank line or a comment; otherwise (indentation, kind, key,
    value), kind one of key, open (a key with no value), item, item-key."""
    if line == '':
        return None
    if line.endswith(' '):
        raise _Refused('trailing-space', number)
    if line in ('---', '...') or line.startswith('--- ') or line.startswith('... '):
        raise _Refused('document-marker', number)
    content = line.lstrip(' ')
    indent = len(line) - len(content)
    if content.startswith('#'):
        return None
    item = content.startswith('- ')
    if item:
        content = content[2:]
    elif content == '-':
        raise _Refused('line-form', number)
    found = _KEY.match(content)
    if found is None:
        if not item:
            raise _Refused('line-form', number)
        return indent, 'item', None, _value(content, number)
    key, rest = found.group(1), content[found.end():]
    if _comment_only(rest):
        if item:
            raise _Refused('line-form', number)
        return indent, 'open', key, None
    return indent, 'item-key' if item else 'key', key, _value(rest[1:], number)


def _structure(lines):
    """The mapping the lines `lines` hold (_Mapping), read by indentation."""
    root = _Mapping(0)
    stack = [root]
    opened = None
    for number, line in enumerate(lines, 1):
        token = _token(line, number)
        if token is None:
            continue
        indent, kind, key, value = token
        listed = kind in ('item', 'item-key')
        if opened is not None:
            mapping, opened_key, opened_indent, opened_line = opened
            opened = None
            if listed:
                if indent < opened_indent:
                    raise _Refused('indentation', number)
                child = _Sequence(indent)
            else:
                if indent <= opened_indent:
                    raise _Refused('empty-value', opened_line)
                child = _Mapping(indent)
            mapping.entries[opened_key] = child
            stack.append(child)
        while True:
            top = stack[-1]
            if indent == top.indent and listed == isinstance(top, _Sequence):
                break
            if indent > top.indent or (indent == top.indent and isinstance(top, _Mapping)) or len(stack) == 1:
                raise _Refused('indentation', number)
            stack.pop()
        if isinstance(top, _Sequence):
            if kind == 'item':
                top.items.append(value)
            else:
                child = _Mapping(indent + 2)
                child.entries[key] = value
                top.items.append(child)
                stack.append(child)
            continue
        if key in top.entries:
            raise _Refused('duplicate-key', number)
        if kind == 'open':
            top.entries[key] = None
            opened = (top, key, indent, number)
        else:
            top.entries[key] = value
    if opened is not None:
        raise _Refused('empty-value', opened[3])
    return root


def _lines(data):
    """The lines of the compose `data` (bytes), each without its line end,
    after the checks of its bytes."""
    if len(data) > COMPOSE_MAX_BYTES:
        raise _Refused('size')
    number = 1
    for at, byte in enumerate(data):
        if byte == 0x0A:
            number += 1
        elif byte == 0x0D:
            if data[at + 1:at + 2] != b'\n':
                raise _Refused('carriage-return', number)
        elif not 0x20 <= byte <= 0x7E:
            raise _Refused('byte', number)
    text = data.decode('ascii').replace('\r\n', '\n')
    lines = text.split('\n')
    if lines and lines[-1] == '':
        lines.pop()
    if len(lines) > COMPOSE_MAX_LINES:
        raise _Refused('lines')
    for number, line in enumerate(lines, 1):
        if len(line) > COMPOSE_LINE_MAX_BYTES:
            raise _Refused('line-length', number)
        if '$' in line.replace(DOLLAR_TEXT, ''):
            raise _Refused('dollar', number)
    return lines


def _text(node, accepted=None):
    """The text of the scalar `node` where it is one (and one of `accepted`
    where given); None otherwise."""
    if not isinstance(node, _Text) or (accepted is not None and node.text not in accepted):
        return None
    return node.text


def _texts(node):
    """The texts of the list `node`, a flow list or a block list of scalars;
    None for anything else."""
    if isinstance(node, _Flow):
        return list(node.items)
    if isinstance(node, _Sequence) and all(isinstance(item, _Text) for item in node.items):
        return [item.text for item in node.items]
    return None


def _service(name, node, has_las):
    """The ServiceValues of the service `name`, whose node is `node`."""
    if not isinstance(node, _Mapping):
        raise _Refused('service-mapping')
    entries = node.entries
    if any(key not in FORM_KEYS[name] for key in entries):
        raise _Refused('service-key')
    if 'container_name' in entries and _text(entries['container_name'], (name,)) is None:
        raise _Refused('container-name')
    if 'privileged' in entries and _text(entries['privileged'], ('true',)) is None:
        raise _Refused('privileged')
    if _text(entries.get('image'), (SERVICE_IMAGES[name],)) is None:
        raise _Refused('image')
    if 'restart' in entries and _text(entries['restart'], RESTART_VALUES[name]) is None:
        raise _Refused('restart')
    if 'networks' in entries and _texts(entries['networks']) != ['ethernity']:
        raise _Refused('service-networks')
    if 'devices' in entries and _texts(entries['devices']) != [DEVICE]:
        raise _Refused('devices')
    devices = 'devices' in entries
    if name == LAS:
        if any(key in entries and not isinstance(entries[key], _Text) for key in ('entrypoint', 'command')):
            raise _Refused('las-text')
        if 'ports' in entries:
            ports = entries['ports']
            if not (isinstance(ports, _Sequence) and len(ports.items) == 1 and isinstance(ports.items[0], _Mapping)
                    and {key: _text(value) for key, value in ports.items[0].entries.items()} == LAS_PORT):
                raise _Refused('ports')
        if 'healthcheck' in entries:
            check = entries['healthcheck']
            if not (isinstance(check, _Mapping) and set(check.entries) == {'test', *LAS_HEALTHCHECK}
                    and _texts(check.entries['test']) == LAS_HEALTHCHECK_TEST
                    and all(_text(check.entries[key]) == value for key, value in LAS_HEALTHCHECK.items())):
                raise _Refused('healthcheck')
        return ServiceValues(devices, 'ports' in entries, 'healthcheck' in entries, False, None, (), False)
    if 'entrypoint' in entries:
        entrypoint = entries['entrypoint']
        if not (isinstance(entrypoint, _Text) and entrypoint.kind != 'plain' and entrypoint.text == ''):
            raise _Refused('entrypoint')
    command = None
    if 'command' in entries:
        command = _texts(entries['command'])
        if command is None or not 1 <= len(command) <= COMMAND_MAX_WORDS or not all(
                COMMAND_WORD.fullmatch(word) for word in command):
            raise _Refused('command')
        command = tuple(command)
    environment = []
    if 'environment' in entries:
        node = entries['environment']
        if not isinstance(node, _Sequence) or not all(isinstance(item, _Text) for item in node.items):
            raise _Refused('environment')
        for item in node.items:
            env_name, equals, value = item.text.partition('=')
            if not equals or env_name not in ENVIRONMENT_VALUES or any(env_name == seen for seen, _ in environment):
                raise _Refused('environment')
            if ENVIRONMENT_VALUES[env_name].fullmatch(value) is None:
                raise _Refused('environment-value')
            environment.append((env_name, value))
    if 'depends_on' in entries and (not has_las or _texts(entries['depends_on']) != [LAS]):
        raise _Refused('depends-on')
    return ServiceValues(devices, False, False, 'entrypoint' in entries, command, tuple(environment),
                         'depends_on' in entries)


def _form(root):
    """The ComposeValues of the read compose `root`."""
    if any(key not in ('version', 'services', 'networks') for key in root.entries):
        raise _Refused('top-level-key')
    if 'version' in root.entries and (_text(root.entries['version']) is None
                                      or VERSION.fullmatch(root.entries['version'].text) is None):
        raise _Refused('version')
    services = root.entries.get('services')
    if not isinstance(services, _Mapping):
        raise _Refused('services')
    networks = root.entries.get('networks')
    if not (isinstance(networks, _Mapping) and list(networks.entries) == ['ethernity']
            and isinstance(networks.entries['ethernity'], _Mapping)
            and list(networks.entries['ethernity'].entries) == ['external']
            and _text(networks.entries['ethernity'].entries['external'], ('true',)) is not None):
        raise _Refused('networks')
    if any(name not in SERVICES for name in services.entries):
        raise _Refused('service-name')
    if TRUSTEDZONE not in services.entries:
        raise _Refused('trustedzone')
    has_las = LAS in services.entries
    return ComposeValues(OrderedDict((name, _service(name, services.entries[name], has_las))
                                     for name in SERVICES if name in services.entries))


def compose_values(data):
    """(ComposeValues, None) for the compose whose bytes are `data` where the
    reader reads them and they hold the form (the module's text); (None,
    ComposeRefusal) naming the first rule that refuses them otherwise: the
    reader's rules over the whole compose before the form's."""
    try:
        return _form(_structure(_lines(data))), None
    except _Refused as refused:
        return None, ComposeRefusal(refused.rule, refused.line)


# The start of every las service: the image's start script, which runs its
# arguments (exec), and the LAS bound to IPv4. A pynithy tree's LAS then
# writes no log file and runs without its image's watchdog.
LAS_ENTRYPOINT = '/las_entrypoint.sh'
LAS_COMMAND = '/usr/local/bin/las -a 0.0.0.0'
# The restart policy of every service.
RESTART_POLICY = 'on-failure:20'
# The device nodes an SGX host may hold: the enclave's and the provision node
# of the kernel's driver, and the one node of the out-of-tree driver.
SGX_ENCLAVE = '/dev/sgx_enclave'
SGX_PROVISION = '/dev/sgx_provision'
ISGX = '/dev/isgx'
DEVICE_NODES = (SGX_ENCLAVE, SGX_PROVISION, ISGX)
# The lines of every etny-securelock service, whose image and command are the
# request's: its container holds no capability and gains none.
SECURELOCK_RIGHTS = ('    cap_drop: [ "ALL" ]', '    security_opt: [ "no-new-privileges:true" ]')
# The memory probe's own file (compose_file_text with a probe's size): the
# environment entry of its enclave, etny-trustedzone, that starts the
# enclave with EDMM off, and the GiB its memory limit holds above the size,
# the probe's heap (the size and one GiB) and one GiB for the runtime.
EDMM_OFF = ('SCONE_EDMM_MODE', 'disable')
PROBE_MEMORY_ABOVE_SIZE_GIB = 2


def probe_memory_limit(size):
    """The memory limit of the probe of `size` GiB as the file writes it:
    the size and PROBE_MEMORY_ABOVE_SIZE_GIB, in GiB (`<n>G`)."""
    return f"{int(size) + PROBE_MEMORY_ABOVE_SIZE_GIB}G"


def order_values(request, certified):
    """The values an order's docker-compose.yml is written from
    (ComposeValues): of `request`, the request's compose, its etny-securelock
    where it has one; of `certified`, the compose of the certified build the
    request's image tree holds, its etny-trustedzone and, where it has one,
    its las. An enclave depends on las where the file has one and nowhere
    else, whatever its own compose holds. Nothing else of either is taken."""
    taken = {LAS: certified.services.get(LAS), SECURELOCK: request.services.get(SECURELOCK),
             TRUSTEDZONE: certified.services[TRUSTEDZONE]}
    with_las = taken[LAS] is not None
    return ComposeValues(OrderedDict(
        (name, taken[name] if name == LAS else taken[name]._replace(depends_on=with_las))
        for name in SERVICES if taken[name] is not None))


def service_devices(name, held):
    """The device nodes the service `name` is given on a host that holds
    `held` of DEVICE_NODES: on a host that holds ISGX and no SGX_ENCLAVE,
    ISGX alone; else SGX_ENCLAVE and, for las, whose quotes need it,
    SGX_PROVISION, each where it is held."""
    if ISGX in held and SGX_ENCLAVE not in held:
        return [ISGX]
    return [node for node in ((SGX_ENCLAVE, SGX_PROVISION) if name == LAS else (SGX_ENCLAVE,)) if node in held]


def compose_file_text(values, queues, devices, cas_address=None, probe_size=None, mounts=None):
    """The text of an order's docker-compose.yml from `values`
    (ComposeValues) for a host that holds the device nodes `devices` (those
    of DEVICE_NODES): the services of `values` in the order of SERVICES, each
    with its container name, its image (IMAGE_REFERENCES), the restart policy
    RESTART_POLICY, the network ethernity and, whether or not the compose's
    service has devices, the nodes service_devices gives it, with no
    `devices` key where it gives none; no service is privileged, and
    etny-securelock holds SECURELOCK_RIGHTS; las with the LAS start
    LAS_ENTRYPOINT and LAS_COMMAND and, where the compose's las has them,
    LAS_PORT and the healthcheck LAS_HEALTHCHECK (LAS_HEALTHCHECK_TEST and
    LAS_HEALTHCHECK's values); an enclave with its empty entrypoint, its command and its environment entries where
    `values` holds them, SCONE_QUEUES at `queues` and SCONE_CAS_ADDR at
    `cas_address` where one is given, the one item of `volumes` that `mounts`
    ({an enclave's service: the item}, None for none) names for it, no other
    service holding a `volumes` key, and depends_on las where `values`
    holds it; the external network ethernity. The file of the memory probe
    of `probe_size` GiB (None: an order's or an integration test's file,
    which holds neither) gives etny-trustedzone alone EDMM_OFF after its
    environment entries and the memory limit probe_memory_limit(probe_size)
    under deploy.resources.limits.memory, the file's version 3.2 holding no
    mem_limit. The file holds no `$`. Raises ValueError where `queues` is no
    number of SCONE_QUEUES's pattern, `cas_address` none of CAS_ADDRESS's or
    `probe_size` no whole number of at least 1."""
    queues = str(queues)
    if '$' in queues or ENVIRONMENT_VALUES['SCONE_QUEUES'].fullmatch(queues) is None:
        raise ValueError(f"{queues!r} is no SCONE_QUEUES count")
    if cas_address is not None and (len(cas_address) > 253 or CAS_ADDRESS.fullmatch(cas_address) is None):
        raise ValueError(f"{cas_address[:80]!r} is no CAS address of the form")
    if probe_size is not None and (isinstance(probe_size, bool) or not isinstance(probe_size, int) or probe_size < 1):
        raise ValueError(f"{probe_size!r} is no probe size in GiB")
    lines = ["version: '3.2'", "services:"]
    for name, service in values.services.items():
        lines += [f"  {name}:", f"    container_name: {name}", f"    image: {IMAGE_REFERENCES[name]}"]
        if name == LAS:
            lines += [f'    entrypoint: "{LAS_ENTRYPOINT}"', f'    command: "{LAS_COMMAND}"']
        else:
            if service.entrypoint:
                lines.append('    entrypoint: ""')
            if service.command is not None:
                lines.append('    command: [ ' + ', '.join(f'"{word}"' for word in service.command) + ' ]')
            environment = list(service.environment)
            if probe_size is not None and name == TRUSTEDZONE:
                environment.append(EDMM_OFF)
            if environment:
                lines.append("    environment:")
                for env_name, value in environment:
                    if env_name == 'SCONE_QUEUES':
                        value = queues
                    elif env_name == 'SCONE_CAS_ADDR' and cas_address is not None:
                        value = cas_address
                    lines.append(f'      - "{env_name}={value}"')
        lines += [f"    restart: {RESTART_POLICY}", "    networks:", "      - ethernity"]
        nodes = service_devices(name, devices)
        if nodes:
            lines += ["    devices:"] + [f'      - "{node}:{node}"' for node in nodes]
        if name != LAS and name in (mounts or {}):
            lines += ["    volumes:", f'      - "{mounts[name]}"']
        if name == SECURELOCK:
            lines += SECURELOCK_RIGHTS
        if service.ports:
            lines += ["    ports:"] + [f"      {'-' if at == 0 else ' '} {key}: {LAS_PORT[key]}"
                                       for at, key in enumerate(('target', 'published', 'protocol', 'mode'))]
        if service.healthcheck:
            lines += ["    healthcheck:", '      test: [ ' + ', '.join(f'"{word}"' for word in LAS_HEALTHCHECK_TEST)
                      + ' ]'] + [f"      {key}: {value}" for key, value in LAS_HEALTHCHECK.items()]
        if service.depends_on:
            lines += ["    depends_on:", f"      - {LAS}"]
        if probe_size is not None and name == TRUSTEDZONE:
            lines += ["    deploy:", "      resources:", "        limits:",
                      f"          memory: {probe_memory_limit(probe_size)}"]
    lines += ["networks:", "  ethernity:", "    external: true"]
    return "\n".join(lines) + "\n"
