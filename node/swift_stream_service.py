from minio import Minio
from minio.error import S3Error
import urllib3
from urllib3.exceptions import ConnectTimeoutError, HTTPError, NewConnectionError, ProtocolError, ReadTimeoutError
from urllib3.util import Retry, Timeout
from utils import DeadlinePassed, run_subprocess_bounded, run_subprocess_status, taken_within, time_left, waited, \
    waits_ask
from xml.etree import ElementTree
import contextlib
import functools
import math
import os
import re
import threading
import time

import store_access

# The object store's compose, node/docker/docker-compose-swift-stream.yml
# beside this file: the file `../docker/docker-compose-swift-stream.yml`
# names from a network's base path node/<network>, the working directory
# every network's handle moves to (CacheConfig.base_path) before it builds
# its SwiftStreamService and before an order or a test runs this compose.
SWIFT_STREAM_COMPOSE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'docker',
                                    'docker-compose-swift-stream.yml')
# The store's data directory, the host's side of the volume of that compose,
# which docker makes where the store first starts.
STORE_DATA = os.path.join(os.path.dirname(SWIFT_STREAM_COMPOSE), 'etny-swift-stream-data')
# How long `docker-compose up -d swift-stream` of the object store runs
# before its process group is ended: a chosen value, for a pull of the
# object store's image where docker does not hold it; an order's run of it
# is bounded by its start deadline too.
OBJECT_STORE_UP_SECONDS = 600
# How long each docker command on the store's container (its start, its stop,
# its removal) runs before its group is ended: a chosen value, the bound of
# the agent's docker commands that change a container.
OBJECT_STORE_START_SECONDS = 120


# How long the listing of the store's containers runs (_store_containers), a
# chosen value, as the agent's other listings of docker.
OBJECT_STORE_LOOK_SECONDS = 15
# The most the wait for the root's answer takes at the end of a call of
# object_store_up, a chosen value.
OBJECT_STORE_ANSWER_SECONDS = 60
# The name of the store's container, and the form of the name a docker-compose
# of the first generation leaves it under where its `up` ended after the
# container was renamed and before one was made in its place (docker-compose
# 1.29.2 on docker 29.9.2, `up -d` over a container of another environment:
# exit 255).
STORE_CONTAINER = 'etny-swift-stream'
STORE_LEFTOVER = re.compile(r'[0-9a-f]{12}_' + re.escape(STORE_CONTAINER))
# The label of the store's container that holds its form
# (store_access.store_form), the agent's own mark, which the compose writes
# from store_access.FORM_VARIABLE and _store_containers reads.
STORE_FORM_LABEL = 'cloud.ethernity.store.form'

# One call at a time in the process brings the store up: the handles of its
# networks are built beside each other and beside an order, a test or a
# probe.
_up_lock = threading.Lock()
# The forms for which a call of this process removed a container of another
# form and found again one of another form after its `up`: no later call
# removes the store's container for one of them.
_forms_not_taken = set()
# Whether the store's first start of this process has passed
# (object_store_start).
_store_started = False


def object_store_up(logger, timeout=OBJECT_STORE_UP_SECONDS):
    """Brings the store's container to this agent's form and up, and waits
    until the store answers its root; whether it did. The caller holds the
    task slot and no enclave of a run stands, as at object_store_start: this
    is the one place of the agent that stops or removes the store's
    container.

    One call at a time in the process (_up_lock); `timeout` seconds from its
    entry, which the wait for the others is part of, bound all of it. In
    order:
    - the root's file written back where it holds the process's root no more
      (store_access.keep_root_file);
    - one listing of the store's containers (_store_containers); where docker
      does not answer it, no command follows and the wait below decides;
    - each container of STORE_LEFTOVER's form is removed (`docker rm -f`);
    - where STORE_CONTAINER stands under another form than
      store_access.store_form's, or under none, it is stopped (`docker
      stop`) and removed (`docker rm -f`), its data directory, a directory of
      the host, left as it is;
    - `docker-compose -f SWIFT_STREAM_COMPOSE up -d swift-stream` in the
      environment of the store's compose
      (store_access.compose_environment), which makes the container where
      none stands, starts one that stopped and leaves one that runs alone;
    - where the call removed a container, the listing once more: a container
      that stands under another form again is left from there on
      (_forms_not_taken);
    - the store's answer to its root waited for, OBJECT_STORE_ANSWER_SECONDS
      at most (store_access.await_root); where none came, one line says what
      the last try met.
    A command that exits with another code than 0 or passes its bound is
    logged and decides nothing, and none is made twice."""
    until = time.monotonic() + timeout
    with _alone(logger, timeout) as alone:
        return alone and _bring_up(logger, until)


def object_store_start(logger, allowed):
    """The start of the store where no run's enclaves stand, at the process's
    start and at the construction of each network's handle: object_store_up's
    steps where `allowed()` answers True, asked before the other starts of
    the store are waited for and again after it, and nothing otherwise. Until
    one has passed in the process, each also makes the sweep of the store's
    users (store_access.sweep) once the store answers its root, `allowed()`
    asked once more before it: one whose store does not answer, or whose
    sweep fails, which one line says, leaves the first start to the next.
    OBJECT_STORE_UP_SECONDS from its entry bound all of it."""
    global _store_started
    until = time.monotonic() + OBJECT_STORE_UP_SECONDS
    if not allowed():
        return
    with _alone(logger, OBJECT_STORE_UP_SECONDS) as alone:
        if not alone or not allowed() or not _bring_up(logger, until) or _store_started or not allowed():
            return
        try:
            store_access.sweep(logger, until)
        except (Exception, DeadlinePassed) as error:
            logger.warning(f"The object store's users were not removed at its first start "
                           f"({store_access.shown(error)}); the next start of the store removes them")
        else:
            _store_started = True


@contextlib.contextmanager
def _alone(logger, seconds):
    """Whether the block runs as the one start of the store of the process
    (_up_lock), which it waits for at most `seconds`; one line says where it
    does not."""
    alone = taken_within(_up_lock, seconds)
    if not alone:
        logger.warning(f"The object store was not started within {round(seconds)} s: another start of it runs")
    try:
        yield alone
    finally:
        if alone:
            _up_lock.release()


def _bring_up(logger, until):
    """object_store_up's steps, ended by `until` (time.monotonic())."""
    try:
        root = store_access.store_root(logger)
        store_access.keep_root_file(logger)
        form = store_access.store_form(SWIFT_STREAM_COMPOSE, root)
    except OSError as error:
        logger.warning(f"The object store was not started: a file of it was not read or written ({error})")
        return False

    def run(what, args, seconds, env=None):
        code, _ = run_subprocess_status(args, min(seconds, until - time.monotonic()), logger, env=env)
        if code != 0:
            logger.warning(f"The object store's {what} " + (
                "was not started or was ended at its bound" if code is None else f"exited {code}"))

    standing = _store_containers(until)
    if standing is None:
        logger.warning("Docker did not answer the listing of the object store's containers: none of them is started "
                       "or removed")
    else:
        removed = False
        for name in standing:
            if STORE_LEFTOVER.fullmatch(name):
                logger.warning(f"The object store's container {name}, which an ended docker-compose up left under that "
                               f"name, is removed")
                run(f"docker rm -f {name}", ['docker', 'rm', '-f', name], OBJECT_STORE_START_SECONDS)
                removed = True
        if standing.get(STORE_CONTAINER, form) != form and form not in _forms_not_taken:
            logger.warning(f"The object store's container {STORE_CONTAINER} stands in another form than this agent's: "
                           f"it is stopped and removed, and made anew on its data")
            run("docker stop", ['docker', 'stop', STORE_CONTAINER], OBJECT_STORE_START_SECONDS)
            run("docker rm -f", ['docker', 'rm', '-f', STORE_CONTAINER], OBJECT_STORE_START_SECONDS)
            removed = True
        run("compose up", ['docker-compose', '-f', SWIFT_STREAM_COMPOSE, 'up', '-d', 'swift-stream'],
            OBJECT_STORE_UP_SECONDS, store_access.compose_environment(root, form))
        if removed and form not in _forms_not_taken \
                and (_store_containers(until) or {}).get(STORE_CONTAINER, form) != form:
            _forms_not_taken.add(form)
            logger.warning(f"The object store's container {STORE_CONTAINER} stands in another form again after its "
                           f"compose up: {SWIFT_STREAM_COMPOSE} gives it none or another, and this agent removes it no "
                           f"more until it is started again")
    left = min(OBJECT_STORE_ANSWER_SECONDS, until - time.monotonic())
    if left <= 0:
        return False
    met = store_access.await_root(logger, left)
    if met is not None:
        logger.warning(f"The object store did not answer its root within {round(left)} s; the last try met {met}")
    return met is None


def _store_containers(until):
    """{name: the value of STORE_FORM_LABEL, '' for none} of STORE_CONTAINER
    and of every container of STORE_LEFTOVER's form that docker holds,
    running or not, by one listing that prints each container's names and
    that label alone, within OBJECT_STORE_LOOK_SECONDS and by `until`
    (time.monotonic()). Empty where it answers that none stands; None where
    docker does not answer it (an exit other than 0, or none at its
    bound)."""
    code, output = run_subprocess_bounded(
        ['docker', 'ps', '-a', '--filter', f'name={STORE_CONTAINER}', '--format',
         '{{.Names}}\t{{.Label "' + STORE_FORM_LABEL + '"}}'],
        min(OBJECT_STORE_LOOK_SECONDS, until - time.monotonic()))
    if code != 0:
        return None
    standing = {}
    for line in output.splitlines():
        names, _, form = line.partition('\t')
        for name in names.split(','):
            if name == STORE_CONTAINER or STORE_LEFTOVER.fullmatch(name):
                standing[name] = form.strip()
    return standing


def no_answer(status):
    """Whether an answer of `status` is the store's not having answered:
    499, and 500 and above, with a body or without. A store that ends
    answers so what it may have done (a put answered 499 is often stored),
    one that starts what it does not do yet; its refusal of a login is 403,
    an object or a bucket that is not there 404."""
    return status == 499 or status >= 500


# The time-out of a connection and of a read, and the retries, of each
# request of the store's client: the values minio 7.2.13 and 7.2.20 give the
# pool they make where none is given (Minio.__init__), the statuses tried
# again no_answer's.
STORE_REQUEST_SECONDS = 300
STORE_RETRIES = Retry(total=5, backoff_factor=0.2, status_forcelist=[499, *range(500, 600)])
# How long the construction of a SwiftStreamService waits for the store's
# first answer, its restarts of the store's container included: a chosen
# value.
STORE_CONNECT_SECONDS = 300
# The most bytes of an object's body read_object asks the client for at once.
OBJECT_READ_BYTES = 1024 * 1024
# The most restarts of the store one call of SwiftStreamService makes
# (restart_etny_swift_stream_and_reconnect, one_call).
STORE_RESTARTS_PER_CALL = 3
# How long one restart of the store takes at most in a call of a thread that
# holds no deadline: the container's start, the wait after it and the store's
# first answer. A read that a deadline cut after as long without a byte is of a
# store that was not reached (_StorePool). A chosen value.
STORE_REPAIR_SECONDS = 60
# The wait before a request the store did not take is sent again while a
# deadline holds (_StorePool), and before a step it did not do is made again
# (_again), a chosen value.
STORE_RETRY_WAIT_SECONDS = 1
# How long a request the store does not take is sent again under a deadline
# before the call that made it sees to the store's container (_StorePool,
# _repaired), a chosen value.
STORE_UNTAKEN_SECONDS = 10
# How many times one call of a thread that holds no deadline makes a step the
# store did not do (_again): a put of an object answered by no answer of the
# store, a bucket's creation or its removal; a chosen value.
STORE_TRIES = 3
# The parts an upload of the store's client sends at once: one, so that every
# request of a call is made in the thread that made the call (minio's
# put_object sends the parts of an object above one part from a pool of its
# own threads where this is above 1).
STORE_PARALLEL_UPLOADS = 1
# The S3 error codes of an object or a bucket that is not there; of a store
# that refuses the login of the request, which for the root's is a store that
# stands under another root; and of an upload in parts one of whose requests
# was answered and not done: a part without its ETag at the upload's end, and
# an end made again after one that was stored.
ABSENT = ('NoSuchKey', 'NoSuchBucket')
ROOT_REFUSALS = ('AccessDenied', 'InvalidAccessKeyId', 'SignatureDoesNotMatch')
UPLOAD_NOT_DONE = ('InvalidPart', 'NoSuchUpload')
# The upload's ID in the address of a request of an upload in parts, which
# differs between two uploads of the same object.
UPLOAD_ID = re.compile(r'uploadId=[^&]*')


class StoreUnanswered(Exception):
    """The store did not answer a request: no connection was had, its answer
    is none (no_answer), or what it answered is not what a right answer
    carries (an object's without its ETag, a body of another length than it
    names)."""


class StoreUntaken(StoreUnanswered):
    """The store did not take a request of a thread that holds a deadline
    for STORE_UNTAKEN_SECONDS, each try refused or reset before an answer or
    answered by none (no_answer)."""


class StoreRefused(Exception):
    """The store refused the agent's root (ROOT_REFUSALS)."""


class StoreDeadlinePassed(Exception):
    """Raised for a request of a thread whose deadline has passed
    (SwiftStreamService.within), by _StorePool and _repaired. An Exception,
    which the client's code passes on as it passes any failure of a request;
    the service's call that made the request raises utils.DeadlinePassed
    from it (one_call)."""


class StoreNotReached(StoreDeadlinePassed):
    """The store did not take a request up to the deadline, or took it and
    did not answer it. Its last try that the deadline did not cut was refused
    or reset before an answer, answered by none (no_answer), or given no byte
    of an answer within its read's time; or a read, the deadline's or its
    own, ended after STORE_REPAIR_SECONDS or more without a byte of the
    store. A read cut sooner, with no such try before it, is a
    StoreDeadlinePassed: the store may have been answering."""


# What a call of the store's client raises where the store did not answer: a
# connection that was not had or that ended before its answer's body did, and
# a body that is none of the documents the client reads from it (an answer of
# status 200 with an empty body).
UNANSWERED = (StoreUnanswered, HTTPError, ElementTree.ParseError)


def one_call(method):
    """`method` of SwiftStreamService as one call of the service: the
    outermost call standing in a thread starts its counts of the store's
    restarts and of the steps the store did not do at 0 and its requests the
    store did not take at none, and the calls it makes count into them. An
    exception the call raises while the thread's deadline
    (SwiftStreamService.within) has passed, a StoreDeadlinePassed among
    them, is raised as utils.DeadlinePassed from it, in the thread that made
    the call. Where the waits of that thread ask something (utils.asking),
    the outermost call is made on a thread of its own under the same
    deadline, what they ask asked while it lasts (utils.waited)."""
    @functools.wraps(method)
    def call(self, *args, **kwargs):
        calls = self._calls()
        depth = getattr(calls, 'depth', 0)
        if depth == 0 and waits_ask():
            deadline = self.deadline

            def made():
                with self.within(deadline):
                    return call(self, *args, **kwargs)
            return waited(made)
        if depth == 0:
            calls.restarts = calls.undone = 0
            calls.untaken = {}
        calls.depth = depth + 1
        try:
            return method(self, *args, **kwargs)
        except Exception as error:
            deadline = self.deadline
            if isinstance(error, StoreDeadlinePassed) or (deadline is not None and time.monotonic() >= deadline):
                raise DeadlinePassed(f"the object store's {method.__name__}: the deadline passed ({error})") \
                    from error
            raise
        finally:
            calls.depth = depth
    return call


class _StorePool(urllib3.PoolManager):
    """The pool of the store's client. An answer that is none (no_answer) is
    never the request's: it is sent again, or raised as StoreUnanswered.

    While the thread that sends a request holds no deadline
    (SwiftStreamService.within), minio's own time-outs and STORE_RETRIES
    hold. While it holds one, each try of a request waits for its connection
    and for each read at most what is left of it; a request the store did
    not take (a connection refused or reset before an answer, or no_answer's
    status) is sent again STORE_RETRY_WAIT_SECONDS later, for
    STORE_UNTAKEN_SECONDS, after which StoreUntaken is raised, or not at all
    where the thread asks once (SwiftStreamService.try_connect_minio:
    StoreUnanswered), and none is sent once the deadline has passed. The
    deadline's end, between two tries or in a read it cuts, is raised as
    StoreNotReached where a request of the service's call (one_call), this
    one or one made before it, was not taken, or was given no byte of an
    answer for STORE_REPAIR_SECONDS or more, and was not answered since (the
    service's `untaken`, where the next request of the client finds it too:
    the abort of an upload in parts after the part that was not answered),
    and where this read had waited as long; as StoreDeadlinePassed
    otherwise: Exceptions, never a BaseException inside the client's code."""

    def __init__(self, service):
        super().__init__(timeout=Timeout(connect=STORE_REQUEST_SECONDS, read=STORE_REQUEST_SECONDS), maxsize=10,
                         retries=STORE_RETRIES)
        self.service = service

    def urlopen(self, method, url, redirect=True, **kw):
        deadline = self.service.deadline
        if deadline is None:
            response = super().urlopen(method, url, redirect=redirect, **kw)
            if not no_answer(response.status):
                return response
            raise StoreUnanswered(f"the object store answered status {_passed_over(response)}")
        request, untaken = (method, UPLOAD_ID.sub('', url)), self.service.untaken
        begun, met = time.monotonic(), None
        while True:
            if met is not None and begun + STORE_UNTAKEN_SECONDS <= time.monotonic() < deadline:
                raise StoreUntaken(f"the object store did not take a request within {STORE_UNTAKEN_SECONDS} s ({met})")
            left = deadline - time.monotonic()
            if left <= 0:
                raise _ended(untaken)
            cut, left = left <= STORE_REQUEST_SECONDS, min(STORE_REQUEST_SECONDS, left)
            try:
                response = super().urlopen(method, url, redirect=redirect,
                                           **dict(kw, timeout=Timeout(connect=left, read=left), retries=False))
            except ReadTimeoutError as error:
                if cut and left < STORE_REPAIR_SECONDS:
                    raise _ended(untaken) from error
                untaken[request] = f"no answer for {left:.0f} s"
                if not cut:
                    raise
                raise StoreNotReached(f"the object store did not answer a request for the {left:.0f} s up to the "
                                      f"deadline") from error
            except (NewConnectionError, ConnectTimeoutError, ProtocolError) as error:
                met = repr(error)
            else:
                if not no_answer(response.status):
                    untaken.pop(request, None)
                    return response
                met = f"status {_passed_over(response)}"
            if self.service.asks_once:
                raise StoreUnanswered(f"the object store did not take a request ({met})")
            untaken[request] = met
            time.sleep(max(0.0, min(STORE_RETRY_WAIT_SECONDS, deadline - time.monotonic())))


def _ended(untaken):
    """What the deadline's end of a request is raised as where the requests
    `untaken` {request: what its last try met} of the service's call were not
    taken: StoreNotReached naming the first of them, StoreDeadlinePassed
    where there is none."""
    for met in untaken.values():
        return StoreNotReached(f"the object store did not take a request up to the deadline ({met})")
    return StoreDeadlinePassed("a request of the object store: the deadline passed")


def _passed_over(response):
    """The status of `response`, whose body is read to its end, its
    connection free for the next request."""
    response.drain_conn()
    response.release_conn()
    return response.status


def _not_stored(put):
    """Why the put of an object that `put()`, a call of the store's client,
    makes is one the store did not answer, whatever it stored; None where
    the answer carries the object's ETag. An ending store answers 200 with
    an empty body and no ETag what it did not do, and every right answer
    carries the ETag. Of an upload in parts, one begun or ended so gives the
    client no document to read, a part answered so is refused at the
    upload's end, and an end made again after one that was stored finds no
    upload (UPLOAD_NOT_DONE). A client that reads the header by its name
    raises KeyError where it is not there."""
    try:
        etag = put().etag
    except KeyError as missing:
        return f"its answer carries no {missing}"
    except ElementTree.ParseError as error:
        return f"its answer holds no document ({error})"
    except S3Error as error:
        if error.code not in UPLOAD_NOT_DONE:
            raise
        return f"the upload in parts was not done ({error.code})"
    return None if etag else "its answer carries no ETag"


class SwiftStreamService:
    """The agent's calls of the object store at `endpoint`, each the store's
    root's (store_access.store_root)."""

    def __init__(self, logger, endpoint: str):
        self.endpoint = endpoint
        self.root = store_access.store_root(logger)
        self.logger = logger

        # The root's first call, and the store's container started
        # (restart_etny_swift_stream_and_reconnect) where that call gives no
        # answer: both within STORE_CONNECT_SECONDS from here.
        try:
            with self.within(time.monotonic() + STORE_CONNECT_SECONDS):
                connected = self.try_connect_minio() or self.restart_etny_swift_stream_and_reconnect()
        except DeadlinePassed as passed:
            raise RuntimeError(f"Failed to connect to MinIO within {STORE_CONNECT_SECONDS} s.") from passed
        if not connected:
            raise RuntimeError("Failed to connect to MinIO after restarting etny-swift-stream.")

    @contextlib.contextmanager
    def within(self, deadline):
        """The calls of the store the block makes in this thread end by
        `deadline` (time.monotonic()): each call, each object a removal
        removes, each request of the client (_StorePool) and each step of a
        restart of the store (restart_etny_swift_stream_and_reconnect) takes
        what is left of it as its bound, none is begun once it has passed,
        and utils.DeadlinePassed is raised then (one_call); None sets none.
        The deadline is the thread's: the calls other threads make meanwhile
        hold none. Inside a block that holds one the earlier of the two
        stands, and the outer block's stands again at the inner one's
        end."""
        calls = self._calls()
        before = self.deadline
        calls.deadline = min((at for at in (before, deadline) if at is not None), default=None)
        try:
            yield
        finally:
            calls.deadline = before

    @property
    def deadline(self):
        """The time.monotonic() value by which the store's calls of this
        thread end while the thread holds a deadline (within); None
        otherwise."""
        return getattr(self._calls(), 'deadline', None)

    def _left(self, step):
        """The seconds left before the deadline this thread holds (within),
        math.inf where it holds none; raises utils.DeadlinePassed naming
        `step` where none is left."""
        return time_left(self.deadline, f"the object store's {step}")

    def _connect_client(self):
        self.client = Minio(
            endpoint=self.endpoint,
            access_key=self.root.access,
            secret_key=self.root.secret,
            secure=False,
            http_client=_StorePool(self)
        )

    def try_connect_minio(self):
        """Whether the store answers its root's list of buckets to a client
        made anew. While the thread holds a deadline (within) the list is
        asked for once: a store that does not take the request is the
        answer. Raises StoreRefused where the store refuses the root."""
        calls = self._calls()
        calls.once = True
        try:
            self._connect_client()
            self.client.list_buckets()
            return True
        except S3Error as error:
            self._refused(error)
            return False
        except Exception:
            return False
        finally:
            calls.once = False

    def _calls(self):
        """The state of the calls of the service in this thread
        (threading.local): `depth`, how many calls of the service stand,
        `restarts`, the restarts the outermost of them made, `undone`, how
        many steps of it the store did not do (_again), `untaken`, its
        requests the store did not take (untaken), `deadline`, the thread's
        (within), and `once`, whether a request the store does not take is
        sent once (try_connect_minio)."""
        return self.__dict__.setdefault('_call_state', threading.local())

    @property
    def untaken(self):
        """{request: what its last try met} of the requests under a deadline
        of this thread's outermost call that the store did not take, or gave
        no byte of an answer for STORE_REPAIR_SECONDS or more, and has not
        answered since (_StorePool), each its method and its address without
        the upload's ID: a call begun anew (_told) makes the same ones."""
        return self._calls().__dict__.setdefault('untaken', {})

    @property
    def asks_once(self):
        """Whether a request of this thread that the store does not take is
        sent once under a deadline (try_connect_minio)."""
        return getattr(self._calls(), 'once', False)

    def restart_etny_swift_stream_and_reconnect(self):
        """Starts the store's container and connects again; True once a
        connection answers. Every method whose request the store did not
        answer calls this and then makes its requests again (_told), so the
        restarts of one call of the service (one_call: the calls it makes
        included) are at most STORE_RESTARTS_PER_CALL; past the cap this
        returns False at once. Raises StoreRefused where the store refuses
        the root (try_connect_minio)."""
        calls = self._calls()
        if getattr(calls, 'restarts', 0) >= STORE_RESTARTS_PER_CALL:
            return False
        calls.restarts = getattr(calls, 'restarts', 0) + 1

        max_attempts = 10
        sleep_seconds = 5

        for attempt in range(1, max_attempts + 1):
            code, _ = run_subprocess_status(["docker", "start", STORE_CONTAINER],
                                            min(OBJECT_STORE_START_SECONDS, self._left("restart")), self.logger)
            if code != 0:
                time.sleep(min(sleep_seconds, self._left("restart")))
                continue
            time.sleep(min(35, self._left("restart")))

            if self.try_connect_minio():
                return True

            if attempt < max_attempts:
                time.sleep(min(sleep_seconds, self._left("restart")))

        return False

    @staticmethod
    def _refused(error):
        """Raises StoreRefused where the S3 error `error` is the store's
        refusal of the root (ROOT_REFUSALS)."""
        if error.code in ROOT_REFUSALS:
            raise StoreRefused(f"the object store refused the agent's root ({error.code}): the store there stands "
                               f"under another root") from error

    def _told(self, what, call, tells=True):
        """`call()`, the requests of the method `what`, made again where the
        store did not answer one of them (UNANSWERED) and its container was
        seen to (_repaired). Where that does not help, where the store
        refuses the root, which no start of it mends, and at any other S3
        error: (False, a text that names `what` and the error) where
        `tells`, the error raised otherwise. Any other exception of the
        client is raised."""
        try:
            while True:
                try:
                    return call()
                except S3Error as error:
                    self._refused(error)
                    raise
                except UNANSWERED as error:
                    if not self._repaired(error):
                        raise
        except (S3Error, StoreRefused, *UNANSWERED) as error:
            if not tells:
                raise
            return False, f"{what} failed: {error}"

    def _repaired(self, error):
        """Whether a call whose request the store did not answer (`error`)
        makes its requests again: once the store's container is started and
        the store answers (restart_etny_swift_stream_and_reconnect), within
        STORE_REPAIR_SECONDS where the thread holds no deadline. Where it
        holds one, a store that does not answer so is asked on to the
        deadline while it takes no request (StoreUntaken), and the deadline,
        once it has passed, is raised as StoreNotReached where the store
        took no request or its start was not over, StoreDeadlinePassed
        otherwise. A request whose answer's head the deadline cut does not
        come here: _StorePool raises it as the one or the other; a body's
        read it cut (_body) does, and is StoreDeadlinePassed."""
        calls, deadline = self._calls(), self.deadline
        if deadline is None:
            try:
                with self.within(time.monotonic() + STORE_REPAIR_SECONDS):
                    return self.restart_etny_swift_stream_and_reconnect()
            except DeadlinePassed:
                return False
        if time.monotonic() >= deadline:
            kind = StoreNotReached if isinstance(error, StoreUntaken) else StoreDeadlinePassed
            raise kind(f"the deadline passed ({error})") from error
        if calls.restarts >= STORE_RESTARTS_PER_CALL:
            return isinstance(error, StoreUntaken)
        try:
            if not self.restart_etny_swift_stream_and_reconnect():
                calls.restarts = STORE_RESTARTS_PER_CALL
        except DeadlinePassed as passed:
            raise StoreNotReached(f"the object store did not answer up to the deadline ({error})") from passed
        return True

    def _stat(self, bucket_name, object_name):
        """The store's stat of the object `object_name` of `bucket_name`;
        None where it answers that the object or the bucket is not there
        (ABSENT). One whose answer carries no ETag is the store's not having
        answered (StoreUnanswered): neither there nor absent, and of no
        size."""
        try:
            stat = self.client.stat_object(bucket_name, object_name)
            etag = stat.etag
        except S3Error as error:
            if error.code in ABSENT:
                return None
            raise
        except KeyError as missing:
            raise StoreUnanswered(f"the object store's answer to a stat carries no {missing}") from None
        if not etag:
            raise StoreUnanswered("the object store's answer to a stat carries no ETag")
        return stat

    def _again(self):
        """Whether this call makes a step the store did not do once more,
        STORE_RETRY_WAIT_SECONDS from here, which are waited here: not where
        it would begin past the thread's deadline, nor, where the thread
        holds none, once the call made STORE_TRIES of such steps."""
        calls, deadline = self._calls(), self.deadline
        calls.undone += 1
        over = calls.undone >= STORE_TRIES if deadline is None \
            else time.monotonic() + STORE_RETRY_WAIT_SECONDS >= deadline
        if not over:
            time.sleep(STORE_RETRY_WAIT_SECONDS)
        return not over

    def _stored(self, put, said):
        """(True, `said`) once the store answered the put of an object
        `put()` makes (_not_stored), made again after each it did not
        (_again); (False, why) where no further one is made."""
        while True:
            why = _not_stored(put)
            if why is None:
                return True, said
            if not self._again():
                return False, f"the object store did not answer the put of an object: {why}"

    @one_call
    def create_bucket(self, bucket_name: str) -> (bool, str):
        """(True, text) where this call made the bucket `bucket_name`: the
        store answered this call's first look that none of the name exists
        and a later one that it stands, so the bucket holds no object of an
        earlier writer. The agent's root is the one login a bucket can be
        made with and the caller holds the task slot, so a bucket that stands
        after the first look is this call's, whatever its creation was
        answered: a creation made again after one the store did and did not
        answer is refused as BucketAlreadyOwnedByYou. A bucket that does not
        stand after its creation is made again (_again). (False, text) where
        one of the name stands at the first look, where it does not stand
        after the last creation, and where the store did not answer, refused
        the root or answered another S3 error (_told). Any other exception of
        the client is raised."""
        self._left("creation of a bucket")
        absent = False

        def create():
            nonlocal absent
            while not self.client.bucket_exists(bucket_name):
                if absent and not self._again():
                    return False, f"create_bucket failed: {bucket_name} does not stand after its creation"
                absent = True
                try:
                    self.client.make_bucket(bucket_name)
                except S3Error as error:
                    if error.code != 'BucketAlreadyOwnedByYou':
                        raise
            if not absent:
                return False, f"Bucket, {bucket_name} already exists!"
            return True, f"Bucket, {bucket_name} successfully created!"
        return self._told("create_bucket", create)

    @one_call
    def delete_bucket(self, bucket_name: str) -> (bool, str):
        """Removes the bucket `bucket_name` with every object in it, each
        version and each delete marker of it included: the bucket's
        listing of versions (list_objects, recursive, include_version), each
        entry removed by the version ID the listing gives, 'null' among
        them, and by its name where the listing gives none, each removal's
        answer read (delete_file). The node's MinIO image lists an object of
        a bucket that was never versioned with the version ID 'null', and
        removes an entry of a bucket whose versioning is enabled or
        suspended only by its version ID, a removal by name adding a delete
        marker; the bucket's versioning state
        is neither read nor changed. A store can answer a removal it did not
        do: where it refuses the bucket's as BucketNotEmpty, and where the
        bucket still stands after it (bucket_exists read back), the steps
        are made again from the listing on (_again). (True, text) where the
        store answers that no bucket of the name exists, before the removal,
        at a request of it or after it; (False, text) where the removal of an
        object is not answered Ok, where the bucket still stands after the
        last removal, and where the store did not answer, refused the root or
        answered another S3 error (_told). Any other exception of the client
        is raised. The deadline the thread holds (within) is read before the
        bucket is asked about and before each object's removal."""
        self._left("removal of a bucket")

        def remove():
            met = None
            while self.client.bucket_exists(bucket_name):
                if met is not None and not self._again():
                    return False, f"delete_bucket failed: {met}"
                met = f"{bucket_name} exists after its removal"
                try:
                    for entry in self.client.list_objects(bucket_name, recursive=True, include_version=True):
                        status, msg = self.delete_file(bucket_name, entry.object_name, entry.version_id)
                        if not status:
                            return False, f"delete_bucket failed: {msg}"
                    self.client.remove_bucket(bucket_name)
                except S3Error as error:
                    if error.code == 'NoSuchBucket':
                        break
                    if error.code != 'BucketNotEmpty':
                        raise
                    met = error
            return True, f"Bucket, {bucket_name} " + ("does not exist" if met is None else "successfully deleted!")
        return self._told("delete_bucket", remove)

    @one_call
    def delete_file(self, bucket_name: str, file_name: str, version_id: str = None) -> (bool, str):
        """Removes the object `file_name` of `bucket_name`, its version
        `version_id` where that is not None: (True, text) where the store
        answered it, (False, text) where it did not answer, refused the root
        or answered an S3 error (_told)."""
        self._left("removal of an object")

        def remove():
            self.client.remove_object(bucket_name, file_name, version_id=version_id)
            return True, f"File, {file_name} successfully deleted!"
        return self._told("delete_file", remove)

    @one_call
    def upload_file(self, bucket_name: str, file_name: str, file_path: str) -> (bool, str):
        """Uploads the file `file_path` as the object `file_name` into the
        bucket `bucket_name` where the store answers that the bucket exists;
        it makes no bucket. (True, text) once the store answered the object
        put (_stored); (False, text) where no bucket of the name exists, and
        where the store did not answer, refused the root or answered an S3
        error (_told). Any other exception of the client is raised."""
        self._left("upload")

        def upload():
            if not self.client.bucket_exists(bucket_name):
                return False, f"upload_file failed: no bucket {bucket_name}"
            return self._stored(
                lambda: self.client.fput_object(bucket_name, file_name, file_path,
                                                num_parallel_uploads=STORE_PARALLEL_UPLOADS),
                f"{file_path} is successfully uploaded to bucket {bucket_name}.")
        return self._told("upload_file", upload)

    @one_call
    def read_object(self, bucket_name: str, file_name: str, max_bytes: int, path: str = None):
        """The object `file_name` of `bucket_name`, read only where it holds
        at most `max_bytes` bytes (None where the caller has none), the one
        read of an object's body the service makes: its size is read first
        (_stat) and a larger one is not asked for; its body is then read
        (_body) and held to the length its own answer names. (True, the
        bytes) where `path` is None; where it is a path, the body is written
        to that file and (True, the count of bytes) answered, and no file
        stands there after a read that does not end whole. (False, why)
        where the object or the bucket is not there or the object is past
        the bound, `why` a text with no ':' that follows the object's name.
        Where the store did not answer (_told), a stat or a body whose
        answer carries no ETag and a body of another length than its answer
        names among them, and where it refused the root or answered another
        S3 error, none of which says anything of the object, that is raised,
        as any other exception of the client is."""
        self._left("read of an object")
        bound = math.inf if max_bytes is None else max_bytes

        def read():
            stat = self._stat(bucket_name, file_name)
            if stat is None:
                return False, "is not in the bucket"
            if stat.size > bound:
                return False, f"holds {stat.size} bytes, more than {max_bytes}"
            return self._body(bucket_name, file_name, bound, path)
        whole = False
        try:
            whole, what = self._told("read_object", read, tells=False)
            return whole, what
        finally:
            if path is not None and not whole and os.path.exists(path):
                os.remove(path)

    def _body(self, bucket_name, file_name, bound, path):
        """(True, the bytes) of the object's body, or, written to the file
        `path` where that is not None, (True, their count), read in pieces
        of at most OBJECT_READ_BYTES as the store holds them, with no
        content coding of it undone. Its answer names the body's length,
        which the bytes read are counted against: past `bound` it is not
        read, and (False, why) is the answer, as for an object that is not
        there. An answer without the object's ETag or without a length, and
        a body of another length than it names, which a connection that ends
        early leaves with no error under urllib3 below 2, raise
        StoreUnanswered."""
        try:
            response = self.client.get_object(bucket_name, file_name)
        except S3Error as error:
            if error.code in ABSENT:
                return False, "is not in the bucket"
            raise
        try:
            length = str(response.headers.get('Content-Length') or '')
            if not response.headers.get('ETag') or not length.isascii() or not length.isdigit():
                raise StoreUnanswered("the object store's answer to a get carries no ETag or no length")
            if int(length) > bound:
                return False, f"holds {int(length)} bytes, more than {bound}"
            count, pieces = 0, []
            with (open(path, 'wb') if path is not None else contextlib.nullcontext()) as sink:
                for piece in response.stream(amt=OBJECT_READ_BYTES, decode_content=False):
                    count += len(piece)
                    if count > int(length):
                        break
                    if sink is None:
                        pieces.append(piece)
                    else:
                        sink.write(piece)
            if count != int(length):
                raise StoreUnanswered(f"the object store's answer to a get names {int(length)} bytes and its body "
                                      f"gave {count}")
            return True, (b''.join(pieces) if path is None else count)
        finally:
            response.close()
            response.release_conn()

    @one_call
    def put_file_content(self, bucket_name: str, object_name: str, object_path: str,
                         object_data: object = None) -> (bool, str):
        """Puts the whole of `object_data` (an io.BytesIO), or of the file
        `object_path` where that is None, as the object `object_name` into
        `bucket_name`: (True, text) once the store answered the object put
        (_stored), (False, text) where it did not answer, refused the root
        or answered an S3 error (_told). Any other exception of the client
        is raised."""
        self._left("upload")

        def put(data, size):
            data.seek(0)
            return self.client.put_object(bucket_name, object_name, data, size,
                                          num_parallel_uploads=STORE_PARALLEL_UPLOADS)

        def put_whole():
            if object_data is not None:
                return put(object_data, len(object_data.getbuffer()))
            with open(object_path, 'rb') as file_data:
                return put(file_data, os.fstat(file_data.fileno()).st_size)
        return self._told("put_file_content", lambda: self._stored(
            put_whole, f"{object_name} is successfully uploaded to bucket {bucket_name}."))

    @one_call
    def object_size(self, bucket_name: str, object_name: str):
        """The size of the object `object_name` of `bucket_name` as the store
        states it (_stat); None where the store answers that the object or
        the bucket is not there. A store that did not answer (_told), one
        that refused the root and any other S3 error are raised, as any
        other exception of the client is."""
        self._left("read of an object's size")

        def size():
            stat = self._stat(bucket_name, object_name)
            return None if stat is None else int(stat.size)
        return self._told("object_size", size, tells=False)

    @one_call
    def object_names(self, bucket_name: str, prefix: str, limit: int):
        """The names of the objects of `bucket_name` that begin with
        `prefix`, at most `limit`, in the store's order (ascending), from its
        listing (list_objects, recursive); none where the store answers that
        no bucket of the name exists. An answer whose body is no listing is
        the store's not having answered (UNANSWERED): that (_told), a store
        that refused the root and any other S3 error are raised, as any
        other exception of the client is."""
        self._left("listing of a bucket")

        def listed():
            names = []
            try:
                for entry in self.client.list_objects(bucket_name, prefix=prefix, recursive=True):
                    if len(names) >= limit:
                        break
                    names.append(entry.object_name)
            except S3Error as error:
                if error.code != 'NoSuchBucket':
                    raise
                return []
            return names
        return self._told("object_names", listed, tells=False)

    @one_call
    def is_object_in_bucket(self, bucket_name: str, object_name: str) -> (bool, str):
        """(True, a text) where the store holds the object `object_name` of
        `bucket_name`, (False, a text) where it answers that the object or
        the bucket is not there (_stat). A store that did not answer (_told),
        one that refused the root and any other S3 error are raised, as any
        other exception of the client is."""
        def look():
            if self._stat(bucket_name, object_name) is None:
                return False, f"{object_name} does not exist in {bucket_name}."
            return True, f"{object_name} exists in {bucket_name}."
        return self._told("is_object_in_bucket", look, tells=False)
