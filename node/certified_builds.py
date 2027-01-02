"""The certified builds of the trustedzones a network's image registry lists,
and the one whose image a request's image tree holds.

A certified build of a name is an image tree of the registry's trustedzone
table whose certificate is set: the registry's list
trustedZoneVersionsHash(name, "v3", i) holds it from then on, in the order of
the certificates, and only grows. Its record (trustedZoneImageDetails) names
its compose. A request's image tree holds a certified build where the config
digest of its etny-trustedzone image is that build's; where two builds give
one digest, the newest of the list is the build (CertifiedBuilds.find).

The digest of a tree (image_digest). An image tree is the storage of a docker
registry. The link of repository etny-trustedzone's tag latest is the text
`sha256:` and 64 lower-case hex digits, nothing before or after it; the
document at that blob is at most scone_image.MANIFEST_MAX_BYTES bytes and its
SHA-256 is the link's. It is one JSON object in UTF-8 whose schemaVersion is
the integer 2 and whose mediaType is one of MANIFEST_TYPES or INDEX_TYPES. Of
an image manifest the digest is its config's digest. Of an image index the
entries docker may pull on linux/amd64 are counted (_pulled): there is exactly
one, of os linux and architecture amd64 and with no variant, and the image
manifest at its digest is read the same way. An object read here (the
document, its config, an index's entries and their platforms) has no key
outside ASCII, no two keys equal without regard to letter case and no name of
KEYS in another letter case; a manifest holds no `manifests`, an index neither
`config` nor `layers`, and no document `fsLayers`. Any other tree gives no
digest and holds no certified build.

What is read is kept (CertifiedBuilds): the list by name, a compose once the
build's record names one, each build's digest once its tree was read, and for each request's tree held the build found for
it, in one file of the network's folder that names the registry, written
beside and moved over the earlier one; a later read of a list begins at the
first index the file does not hold. A build's tree is read from the directory
the node holds of it, else through the node's Kubo, the link and the
documents alone."""
import hashlib
import json
import math
import os
import threading
import time
from collections import namedtuple

import json_bound
from scone_image import DIGEST, LINK_MAX_BYTES, MANIFEST_MAX_BYTES
from utils import DeadlinePassed, WaitGaveWay, canonical_cid, time_left, write_beside

REGISTRY_ROOT = 'docker/registry/v2'
TAG_LINK = f'{REGISTRY_ROOT}/repositories/etny-trustedzone/_manifests/tags/latest/current/link'
MANIFEST_TYPES = ('application/vnd.docker.distribution.manifest.v2+json',
                  'application/vnd.oci.image.manifest.v1+json')
INDEX_TYPES = ('application/vnd.docker.distribution.manifest.list.v2+json',
               'application/vnd.oci.image.index.v1+json')
# The names this module reads in an object of a document, each in this letter
# case alone.
KEYS = {name.lower(): name for name in (
    'schemaVersion', 'mediaType', 'config', 'manifests', 'layers', 'fsLayers', 'digest', 'platform', 'architecture',
    'os', 'variant')}
# The architectures docker takes an entry of an index by on amd64.
PULLED_ARCHITECTURES = ('', 'amd64', 'x86_64', 'x86-64', '386', 'i386', 'i486', 'i586', 'i686')
# The deepest nesting of a document: a value of an entry's platform, itself
# the fourth level, nested 64 deep.
DOCUMENT_MAX_DEPTH = 4 + 64

# How long the read of one build's tree through Kubo, its link and at most two
# documents, takes at most, in seconds: a chosen value.
BUILD_READ_SECONDS = 60
# How long a build whose tree was not read rests before it is read again ahead
# of the requests or for one, in seconds: after its first read that failed,
# and twice as long after each further one, up to the most. Chosen values. An
# order whose start waits for it reads it again at once, and so does any look
# once the node holds its tree.
BUILD_AGAIN_FIRST_SECONDS = 300
BUILD_AGAIN_SECONDS = 3600

# A certified build: its image tree and its compose, both CIDs.
Build = namedtuple('Build', 'tree compose')


class NoBuild(Exception):
    """The image tree holds no certified build of the name; the text says
    why, with no ':'. `compared` is how many builds of the list its image is
    none of, None for a tree that gives no digest."""

    def __init__(self, text, compared=None):
        super().__init__(text)
        self.compared = compared


class NotRead(Exception):
    """Which certified build the image tree holds is not known: the registry's
    list or a build of it was not read."""


class NoDigest(Exception):
    """The files of the tree give no digest."""


class NotWhole(NoDigest):
    """A file of the tree is not the bytes its name or its digest asks for: a
    tag link of another form, a document of another SHA-256. What ends a
    stream before the file's end gives the same."""


class _Pairs(list):
    """A JSON object as the (key, value) pairs of its text, in order."""


def _object(pairs, what):
    """{key: value} of the JSON object `pairs`; NoDigest where it is none or
    its keys are not as the module's text has them."""
    if not isinstance(pairs, _Pairs):
        raise NoDigest(f"{what} is no JSON object")
    found, lowered = {}, set()
    for key, value in pairs:
        lower = key.lower()
        if not key.isascii() or lower in lowered or KEYS.get(lower, key) != key:
            raise NoDigest(f"{what} holds a key outside ASCII, twice or in another letter case")
        lowered.add(lower)
        found[key] = value
    return found


def _no_constant(name):
    raise ValueError(f"{name} is no JSON value")


def _pulled(entry):
    """Whether docker may pull the entry `entry` of an index on linux/amd64:
    it names no platform, or a platform whose os is linux or none and whose
    architecture is one of PULLED_ARCHITECTURES, in any letter case."""
    if 'platform' not in entry:
        return True
    platform = _object(entry['platform'], "an entry's platform")
    texts = [platform.get(name, '') for name in ('os', 'architecture', 'variant')]
    if not all(isinstance(text, str) and text.isascii() for text in texts):
        raise NoDigest("an entry's platform holds a value that is no ASCII text")
    return texts[0].lower() in ('', 'linux') and texts[1].lower() in PULLED_ARCHITECTURES


def _named_digest(holder, what):
    digest = holder.get('digest')
    if not isinstance(digest, str) or DIGEST.fullmatch(digest) is None:
        raise NoDigest(f"{what} names no sha256 digest")
    return digest


def _document(raw):
    """(True, the config digest) of the image manifest `raw`, (False, the
    digest of its one linux/amd64 manifest) of the image index `raw`; NoDigest
    for any other bytes."""
    try:
        top = json_bound.loads(raw.decode('utf-8'), most=DOCUMENT_MAX_DEPTH, object_pairs_hook=_Pairs,
                               parse_constant=_no_constant, parse_int=json_bound.whole_number,
                               parse_float=json_bound.no_number)
    except ValueError as e:
        raise NoDigest("a document is no JSON text") from e
    top = _object(top, "a document")
    version, kind = top.get('schemaVersion'), top.get('mediaType')
    if type(version) is not int or version != 2:
        raise NoDigest("a document's schemaVersion is not 2")
    if 'fsLayers' in top:
        raise NoDigest("a document holds fsLayers")
    if kind in MANIFEST_TYPES:
        if 'manifests' in top:
            raise NoDigest("an image manifest holds manifests")
        what = "an image manifest's config"
        return True, _named_digest(_object(top.get('config'), what), what)
    if kind not in INDEX_TYPES:
        raise NoDigest("a document is neither an image manifest nor an image index")
    if 'config' in top or 'layers' in top or not isinstance(top.get('manifests'), list) or isinstance(
            top['manifests'], _Pairs):
        raise NoDigest("an image index holds no list of manifests alone")
    entries = [_object(entry, "an entry of an image index") for entry in top['manifests']]
    pulled = [entry for entry in entries if _pulled(entry)]
    if len(pulled) != 1:
        raise NoDigest(f"docker may pull {len(pulled)} entries of an image index on linux/amd64")
    platform = dict(pulled[0].get('platform') or ())
    if (platform.get('os'), platform.get('architecture')) != ('linux', 'amd64') or 'variant' in platform:
        raise NoDigest("the entry of an image index docker pulls on linux/amd64 is not of linux and amd64 alone")
    return False, _named_digest(pulled[0], "an entry of an image index")


def image_digest(read):
    """The config digest of the etny-trustedzone image of an image tree by the
    module's rule, `sha256:` and 64 hex digits. `read(path, most)` answers the
    first `most` and one bytes of the tree's file `path`, FileNotFoundError
    raised where the tree has none. Raises NoDigest where the tree gives none,
    NotWhole of it where a file is not the bytes its name or digest asks for,
    and what `read` raises otherwise."""
    def document(digest):
        raw = read(f'{REGISTRY_ROOT}/blobs/sha256/{digest[7:9]}/{digest[7:]}/data', MANIFEST_MAX_BYTES)
        if len(raw) > MANIFEST_MAX_BYTES:
            raise NoDigest(f"a document is longer than {MANIFEST_MAX_BYTES} bytes")
        if hashlib.sha256(raw).hexdigest() != digest[7:]:
            raise NotWhole("a document's bytes do not give its digest")
        return _document(raw)

    try:
        link = read(TAG_LINK, LINK_MAX_BYTES).decode('latin-1')
        if DIGEST.fullmatch(link) is None:
            raise NotWhole("the link of the tag latest is no sha256 digest")
        manifest, digest = document(link)
        if not manifest:
            manifest, digest = document(digest)
            if not manifest:
                raise NoDigest("an image index names another image index")
        return digest
    except FileNotFoundError as e:
        raise NoDigest("the tree has no link of the tag latest or no document it names") from e


class CertifiedBuilds:
    """The certified builds of the trustedzone names of one network's image
    registry `registry` (its address), kept in the file `path` (the module's
    text); through what the newest handle attached (attach). `clock` is
    time.monotonic in the agent."""

    def __init__(self, path, registry, logger, clock=time.monotonic):
        self.path = os.fspath(path)
        self.registry = str(registry).lower()
        self.logger = logger
        self.clock = clock
        self.lock = threading.RLock()
        # {name: [[tree, compose, digest], ...]} in the registry's order,
        # `compose` '' while the build's record named none, `digest` None
        # before the tree was read and '' for a tree that gives
        # none; {request's tree: {name: [build's tree, its compose, the
        # digest]}}.
        self.lists, self.found = self._kept()
        # {tree: (the clock before which the build rests, the seconds of that
        # rest)} of each build whose tree was not read (_not_read).
        self.rests = {}
        self.listed = self.reader = self.open_path = None

    def attach(self, listed, reader, open_path):
        """What a handle reads with: `listed(name, index)` answers the
        registry's entry `index` of `name`, (image tree, compose), the
        compose '' where its record names none, None where the list ends
        before it, both of one block no older than a request whose image is
        judged by it, and raises where the registry gives no answer; `reader(tree)` the `read` of image_digest over the directory
        the node holds of `tree`, None where it holds none; `open_path(path,
        seconds)` the IPFS path `path` (/ipfs/<cid>/...) as a stream to
        read(n) and close(), ended after `seconds`, FileNotFoundError raised
        where the tree has no such path (Storage.open_ipfs_path)."""
        self.listed, self.reader, self.open_path = listed, reader, open_path

    def _kept(self):
        """(lists, found) of the file; both empty where there is none, where
        it names another registry and where it is not of the form."""
        try:
            with open(self.path, encoding='utf-8') as file:
                kept = json.load(file)
            if kept['registry'] != self.registry:
                return {}, {}
            lists = {str(name): [[str(tree), str(compose), None if digest is None else str(digest)]
                                 for tree, compose, digest in builds] for name, builds in kept['lists'].items()}
            found = {str(tree): {str(name): [str(part) for part in build] for name, build in names.items()
                                 if len(build) == 3 and build[1]} for tree, names in kept['found'].items()}
            return lists, found
        except FileNotFoundError:
            return {}, {}
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            self.logger.warning(f"The certified builds kept in {self.path} are not read ({e!r}); they are read anew")
            return {}, {}

    def _keep(self):
        """Writes the file; a write that fails is logged, and the next
        change writes again."""
        try:
            write_beside(self.path, json.dumps({'registry': self.registry, 'lists': self.lists, 'found': self.found}))
        except OSError as e:
            self.logger.warning(f"The certified builds are not written to {self.path} ({e})")

    def count(self, name):
        """How many builds of `name`'s list were read."""
        with self.lock:
            return len(self.lists.get(name, ()))

    def newest(self, name, digest):
        """The newest build of `name`'s list read to give `digest`; None for
        none."""
        with self.lock:
            return next((Build(tree, compose) for tree, compose, given in reversed(self.lists.get(name, ()))
                         if given == digest), None)

    def newest_as(self, build, name):
        """The newest build of `name`'s list read to give the digest the
        build `build` of it gives: `build` itself where no newer one does and
        where its digest is not known."""
        with self.lock:
            digest = next((given for tree, _, given in reversed(self.lists.get(name, ())) if tree == build.tree), None)
            return self.newest(name, digest) if digest else build

    def kept(self, tree, name):
        """The build found for the request's tree `tree` under `name`, as the
        file holds it; None for none."""
        with self.lock:
            build = self.found.get(tree, {}).get(name)
            return None if build is None else Build(*build[:2])

    def held(self, tree, name):
        """kept(tree, name) where it is still the newest build of its digest
        in the list as read; None otherwise."""
        with self.lock:
            build = self.found.get(tree, {}).get(name)
            kept = self.kept(tree, name)
            return kept if kept is not None and self.newest(name, build[2]) == kept else None

    def composes(self):
        """The composes of the builds found for the requests' trees the node
        holds; what was found for any other tree is forgotten."""
        with self.lock:
            if self._forget_absent():
                self._keep()
            return {build[1] for names in self.found.values() for build in names.values()}

    def _forget_absent(self):
        """Forgets what was found for the trees the node does not hold;
        whether there was one."""
        gone = [tree for tree in self.found if self.reader(tree) is None]
        for tree in gone:
            del self.found[tree]
        return bool(gone)

    def grow(self, name):
        """The registry's list of `name` read on from the first index not
        held to its end, each entry whose record named no compose read again
        before; raises what the registry's read raises, what was read
        before it kept."""
        with self.lock:
            bare = [index for index, build in enumerate(self.lists.get(name, ())) if not build[1]]
        read = named = 0
        try:
            for index in bare:
                build = self.listed(name, index)
                if build is not None and build[1]:
                    with self.lock:
                        self.lists[name][index][1] = str(build[1])
                    named += 1
            while True:
                with self.lock:
                    index = len(self.lists.get(name, ()))
                build = self.listed(name, index)
                if build is None:
                    return
                with self.lock:
                    builds = self.lists.setdefault(name, [])
                    if len(builds) == index:
                        builds.append([str(build[0]), str(build[1]), None])
                        read += 1
        finally:
            if read or named:
                with self.lock:
                    self._keep()
            if read:
                self.logger.info(f"The image registry lists {self.count(name)} certified builds of {name}")

    def _unread(self, name, tried=(), resting=True):
        """The newest build of `name`'s list whose tree was not read and is
        none of `tried`, one that rests passed over where `resting`, but
        where the node holds its tree and that gives its digest
        (_digest_of_directory); None for none."""
        with self.lock:
            unread = [(tree, self.rests.get(tree, (-math.inf, 0))[0])
                      for tree, _, digest in reversed(self.lists.get(name, ())) if digest is None and tree not in tried]
        return next((tree for tree, rests in unread
                     if not resting or self.clock() >= rests or self._digest_of_directory(tree)), None)

    def _digest_of_directory(self, tree):
        """image_digest of `tree` from the directory the node holds of it;
        None where it holds none or that gives none."""
        try:
            local = self.reader(tree)
            return None if local is None else image_digest(local)
        except (NoDigest, OSError) as e:
            self.logger.debug(f"The directory of the certified build {tree} gives no digest ({e!r})")
            return None

    def _digest_through_kubo(self, tree, deadline):
        """image_digest of `tree` through the node's Kubo, within
        BUILD_READ_SECONDS and `deadline`."""
        until = time.monotonic() + min(BUILD_READ_SECONDS, time_left(deadline, "the read of a certified build"))

        def read(path, most):
            stream = self.open_path(f'/ipfs/{tree}/{path}',
                                    max(1, math.ceil(time_left(until, "the read of a certified build"))))
            try:
                raw = b''
                while len(raw) <= most:
                    time_left(until, "the read of a certified build")
                    piece = stream.read(most + 1 - len(raw))
                    if not piece:
                        break
                    raw += piece
                return raw
            finally:
                stream.close()
        return image_digest(read)

    def _read(self, name, tree, deadline):
        """Reads the digest of the build `tree` of `name`'s list, from the
        directory the node holds of it where that gives one, else through its
        Kubo; whether it was read. A tree that gives no digest is read: ''. A
        build not read, its own BUILD_READ_SECONDS over among the reasons,
        rests (_not_read). utils.DeadlinePassed is raised where `deadline`
        passed, and what the thread's waits ask is raised through
        (utils.WaitGaveWay)."""
        try:
            if not canonical_cid(tree):
                raise NoDigest("its name is no CID in canonical text")
            digest = self._digest_of_directory(tree) or self._digest_through_kubo(tree, deadline)
        except WaitGaveWay:
            raise
        except DeadlinePassed as e:
            if deadline is not None and time.monotonic() >= deadline:
                raise
            return self._not_read(name, tree, e)
        except NotWhole as e:
            return self._not_read(name, tree, e)
        except NoDigest as e:
            self.logger.info(f"The certified build {tree} of {name} gives no image digest ({e})")
            digest = ''
        except Exception as e:
            return self._not_read(name, tree, e)
        with self.lock:
            for build in self.lists[name]:
                if build[0] == tree:
                    build[2] = digest
            self.rests.pop(tree, None)
            self._keep()
        return True

    def _not_read(self, name, tree, why):
        """The build `tree` of `name`, not read for `why`, rests from now on:
        BUILD_AGAIN_FIRST_SECONDS, said in one line, then twice its last
        rest, at most BUILD_AGAIN_SECONDS, until it is read or the process
        ends. False."""
        with self.lock:
            rested = self.rests.get(tree)
            seconds = BUILD_AGAIN_FIRST_SECONDS if rested is None else min(2 * rested[1], BUILD_AGAIN_SECONDS)
            self.rests[tree] = (self.clock() + seconds, seconds)
        if rested is None:
            self.logger.info(f"The certified build {tree} of {name} was not read ({why}); it is read again in "
                             f"{seconds} s, and a request whose image tree holds none of the others waits")
        return False

    def look(self, name):
        """One step of the builds' reading ahead of the requests: the
        registry's list of `name` read on, then the newest build not read and
        not resting read; whether another waits to be read. A list the
        registry gives no answer for is read on at the next look."""
        try:
            self.grow(name)
        except Exception as e:
            self.logger.debug(f"The image registry gave no list of the certified builds of {name} ({e})")
            return False
        tree = self._unread(name)
        if tree is None:
            return False
        self._read(name, tree, None)
        return self._unread(name) is not None

    def find(self, tree, name, deadline=None, resting=True):
        """The certified build of the trustedzone `name` whose image the
        request's tree `tree`, which the node holds, holds: the newest of the
        list with the digest the tree's directory gives (image_digest), found
        among the builds already read, else once the list is read on and each
        build not read, the newest first, is read, one that rests passed over
        where `resting`. What is found is kept. Raises NoBuild where the tree
        gives no digest, or where every build of the list was read and none
        gives the tree's; NotRead while the list or a build of it is not
        read, and while the record of the build found names no compose; utils.DeadlinePassed where `deadline` (time.monotonic()) passes;
        and what the read of the tree's directory raises."""
        build = self.held(tree, name)
        if build is not None:
            return build
        none = f"its image tree (metadata1 field 1) holds no certified build of the trustedzone {name}"
        local = self.reader(tree)
        if local is None:
            raise NotRead("its image tree is not held")
        try:
            digest = image_digest(local)
        except NoDigest as e:
            self.logger.info(f"The image tree {tree} gives no digest of its etny-trustedzone image ({e})")
            raise NoBuild(none) from None
        build = self.newest(name, digest)
        if build is None or not build.compose:
            try:
                self.grow(name)
            except Exception as e:
                raise NotRead(f"the image registry gave no list of the certified builds of {name} ({e})") from None
            build = self.newest(name, digest)
        tried = set()
        while build is None:
            unread = self._unread(name, tried, resting)
            if unread is None:
                break
            tried.add(unread)
            time_left(deadline, "the read of the certified builds")
            if self._read(name, unread, deadline):
                build = self.newest(name, digest)
        if build is None:
            with self.lock:
                builds = self.lists.get(name, ())
                missing = sum(given is None for _, _, given in builds)
            if missing or not builds:
                raise NotRead(f"{missing} of the {len(builds)} certified builds of {name} the image registry lists are "
                              f"not read")
            raise NoBuild(none, len(builds))
        if not build.compose:
            raise NotRead(f"the image registry's record of the certified build {build.tree} names no compose")
        with self.lock:
            self._forget_absent()
            self.found.setdefault(tree, {})[name] = [build.tree, build.compose, digest]
            self._keep()
        return build


# The CertifiedBuilds of the process by its file, and the lock of the table.
_builds = {}
_builds_lock = threading.Lock()


def builds_of(path, registry, logger):
    """The CertifiedBuilds kept in the file `path` for the image registry
    `registry`, one in the process, made at its first ask and anew for another
    registry: the handles the network's daily restart builds anew share it."""
    with _builds_lock:
        builds = _builds.get(os.fspath(path))
        if builds is None or builds.registry != str(registry).lower():
            builds = _builds[os.fspath(path)] = CertifiedBuilds(path, registry, logger)
        return builds
