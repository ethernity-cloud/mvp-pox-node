from minio import Minio
from minio.error import S3Error
import urllib3
from urllib3.exceptions import ConnectTimeoutError, NewConnectionError, ProtocolError
from urllib3.util import Retry, Timeout
from utils import DeadlinePassed, run_subprocess_bounded, run_subprocess_status, taken_within, time_left, waited, \
    waits_ask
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
# How long `docker-compose up -d swift-stream` of the object store runs
# before its process group is ended: a chosen value, for a pull of the
# object store's image where docker does not hold it; an order's run of it
# is bounded by its start deadline too.
OBJECT_STORE_UP_SECONDS = 600
# How long each docker command on the store's container (its start, its stop,
# its removal) runs before its group is ended: the bound of the agent's
# docker commands that change a container (a chosen value; measured on docker
# 29.9.2, a removal by label took 0.65 s, `down` of three containers that
# take no SIGTERM 10.6 s).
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


# The time-out of a connection and of a read, and the retries, of each
# request of the store's client: the values minio 7.2.13 and 7.2.20 give the
# pool they make where none is given (Minio.__init__).
STORE_REQUEST_SECONDS = 300
STORE_RETRIES = Retry(total=5, backoff_factor=0.2, status_forcelist=[500, 502, 503, 504])
# How long the construction of a SwiftStreamService waits for the store's
# first answer, its restarts of the store's container included: a chosen
# value.
STORE_CONNECT_SECONDS = 300
# The most bytes of an object's body read_object asks the client for at once.
OBJECT_READ_BYTES = 1024 * 1024
# The most restarts of the store one call of SwiftStreamService makes
# (restart_etny_swift_stream_and_reconnect, one_call).
STORE_RESTARTS_PER_CALL = 3
# The wait before a request the store did not take is sent again while a
# deadline holds (_StorePool), a chosen value.
STORE_RETRY_WAIT_SECONDS = 1
# The statuses of an answer with no body that _StorePool takes for a request
# the store did not take: the statuses minio's own pool tries again
# (STORE_RETRIES).
STORE_UNTAKEN_STATUSES = (500, 502, 503, 504)
# The parts an upload of the store's client sends at once: one, so that every
# request of a call is made in the thread that made the call (minio's
# put_object sends the parts of an object above one part from a pool of its
# own threads where this is above 1).
STORE_PARALLEL_UPLOADS = 1


class StoreUnanswered(Exception):
    """The store did not answer a request."""


class StoreDeadlinePassed(Exception):
    """Raised by _StorePool for a request of a thread whose deadline has
    passed (SwiftStreamService.within). An Exception, which the client's
    code passes on as it passes any failure of a request; the service's call
    that made the request raises utils.DeadlinePassed from it (one_call)."""


class StoreNotReached(StoreDeadlinePassed):
    """The store did not take a request up to the deadline: each try was
    refused or reset before an answer, or answered a status of
    STORE_UNTAKEN_STATUSES with no body."""


def one_call(method):
    """`method` of SwiftStreamService as one call of the service: the
    outermost call standing in a thread starts its count of the store's
    restarts at 0, and the calls it makes, its retries of itself among them,
    count into it. An exception the call raises while the thread's deadline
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
            calls.restarts = 0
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
    """The pool of the store's client: minio's own time-outs and retries
    while the thread that sends a request holds no deadline
    (SwiftStreamService.within). While it holds one, each try of a request
    waits for its connection and for each read at most what is left of it;
    a request the store did not take (a connection refused or reset before
    an answer, a status of STORE_UNTAKEN_STATUSES with no body) is sent again
    STORE_RETRY_WAIT_SECONDS later for as long as the deadline lets it, or
    raised as StoreUnanswered where the thread asks once
    (SwiftStreamService.try_connect_minio), every other answer is the
    request's; none is sent once the deadline has passed. The end there is raised as StoreNotReached where the store did
    not take the request, StoreDeadlinePassed otherwise: Exceptions, never
    a BaseException inside the client's code."""

    def __init__(self, service):
        super().__init__(timeout=Timeout(connect=STORE_REQUEST_SECONDS, read=STORE_REQUEST_SECONDS), maxsize=10,
                         retries=STORE_RETRIES)
        self.service = service

    def urlopen(self, method, url, redirect=True, **kw):
        deadline = self.service.deadline
        if deadline is None:
            return super().urlopen(method, url, redirect=redirect, **kw)
        untaken = None
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                if untaken is not None:
                    raise StoreNotReached(f"the object store did not take a request up to the deadline ({untaken})")
                raise StoreDeadlinePassed("a request of the object store: the deadline passed")
            left = min(STORE_REQUEST_SECONDS, left)
            try:
                response = super().urlopen(method, url, redirect=redirect,
                                           **dict(kw, timeout=Timeout(connect=left, read=left), retries=False))
            except (NewConnectionError, ConnectTimeoutError, ProtocolError) as error:
                untaken = repr(error)
            else:
                if response.status not in STORE_UNTAKEN_STATUSES or not _bodiless(method, response):
                    return response
                untaken = f"status {response.status} with no body"
                response.drain_conn()
                response.release_conn()
            if self.service.asks_once:
                raise StoreUnanswered(f"the object store did not take a request ({untaken})")
            time.sleep(max(0.0, min(STORE_RETRY_WAIT_SECONDS, deadline - time.monotonic())))


def _bodiless(method, response):
    """Whether `response`, the answer to a request of `method`, holds no
    body: the answer to a HEAD, or one whose Content-Length is 0."""
    return method == 'HEAD' or response.headers.get('Content-Length') == '0'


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
        answer."""
        calls = self._calls()
        calls.once = True
        try:
            self._connect_client()
            self.client.list_buckets()
            return True
        except Exception:
            return False
        finally:
            calls.once = False

    def _calls(self):
        """The state of the calls of the service in this thread
        (threading.local): `depth`, how many calls of the service stand,
        `restarts`, the restarts the outermost of them made, `deadline`, the
        thread's (within), and `once`, whether a request the store does not
        take is sent once (try_connect_minio)."""
        return self.__dict__.setdefault('_call_state', threading.local())

    @property
    def asks_once(self):
        """Whether a request of this thread that the store does not take is
        sent once under a deadline (try_connect_minio)."""
        return getattr(self._calls(), 'once', False)

    def restart_etny_swift_stream_and_reconnect(self):
        """Restarts the store's container and connects again; True once a
        connection answers. Every method retries an S3 error by calling this
        and then itself again, so the restarts of one call of the service
        (one_call: its retries and the calls it makes included) are at most
        STORE_RESTARTS_PER_CALL; past the cap this returns False at once and
        the caller returns its error."""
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

    @one_call
    def create_bucket(self, bucket_name: str) -> (bool, str):
        """(True, text) where this call made the bucket `bucket_name`: the
        store answered that none of the name exists and make_bucket
        answered, so the bucket holds no object at that moment; (False,
        text) where one of the name exists, and where an S3 error stands
        past the restarts' cap (restart_etny_swift_stream_and_reconnect).
        Any other exception of the client is raised."""
        self._left("creation of a bucket")
        try:
            if not self.client.bucket_exists(bucket_name):
                self.client.make_bucket(bucket_name)
            else:
                return False, f"Bucket, {bucket_name} already exists!"
        except S3Error as err:
            if self.restart_etny_swift_stream_and_reconnect():
                return self.create_bucket(bucket_name)
            else:
                return False, f"create_bucket failed: {err}"

        return True, f"Bucket, {bucket_name} successfully created!"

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
        is neither read nor changed. (True, text) where the store answers
        that no bucket of the name exists, before the removal or after it
        (bucket_exists read back); (False, text) where an object or the
        bucket was not removed,
        or the bucket still exists. An S3 error restarts the store and the
        removal is made again (restart_etny_swift_stream_and_reconnect), or
        answers False past the restarts' cap. Any other exception of the
        client is raised. The deadline the thread holds (within) is read
        before the bucket is asked about and before each object's removal."""
        self._left("removal of a bucket")
        try:
            if not self.client.bucket_exists(bucket_name):
                return True, f"Bucket, {bucket_name} does not exist"
            for entry in self.client.list_objects(bucket_name, recursive=True, include_version=True):
                status, msg = self.delete_file(bucket_name, entry.object_name, entry.version_id)
                if not status:
                    return False, f"delete_bucket failed: {msg}"
            self.client.remove_bucket(bucket_name)
            if self.client.bucket_exists(bucket_name):
                return False, f"delete_bucket failed: {bucket_name} exists after its removal"
        except S3Error as err:
            if self.restart_etny_swift_stream_and_reconnect():
                return self.delete_bucket(bucket_name)
            else:
                return False, f"delete_bucket failed: {err}"

        return True, f"Bucket, {bucket_name} successfully deleted!"

    @one_call
    def delete_file(self, bucket_name: str, file_name: str, version_id: str = None) -> (bool, str):
        """Removes the object `file_name` of `bucket_name`, its version
        `version_id` where that is not None."""
        self._left("removal of an object")
        try:
            self.client.remove_object(bucket_name, file_name, version_id=version_id)
        except S3Error as err:
            if self.restart_etny_swift_stream_and_reconnect():
                return self.delete_file(bucket_name, file_name, version_id)
            else:
                return False, f"delete_file failed: {err}"

        return True, f"File, {file_name} successfully deleted!"

    @one_call
    def upload_file(self, bucket_name: str, file_name: str, file_path: str) -> (bool, str):
        """Uploads the file `file_path` as the object `file_name` into the
        bucket `bucket_name` where the store answers that the bucket exists;
        it makes no bucket. (True, text) once uploaded; (False, text) where
        no bucket of the name exists, and where an S3 error stands past the
        restarts' cap (restart_etny_swift_stream_and_reconnect). Any other
        exception of the client is raised."""
        self._left("upload")
        try:
            if not self.client.bucket_exists(bucket_name):
                return False, f"upload_file failed: no bucket {bucket_name}"
            self.client.fput_object(bucket_name, file_name, file_path, num_parallel_uploads=STORE_PARALLEL_UPLOADS)
        except S3Error as err:
            if self.restart_etny_swift_stream_and_reconnect():
                return self.upload_file(bucket_name, file_name, file_path)
            else:
                return False, f"upload_file failed: {err}"

        return True, f"{file_path} is successfully uploaded to bucket {bucket_name}."

    @one_call
    def read_object(self, bucket_name: str, file_name: str, max_bytes: int, path: str = None):
        """The object `file_name` of `bucket_name`, read only where it holds
        at most `max_bytes` bytes (None where the caller has none), the one read of an
        object's body the service makes: its size is read first
        (stat_object) and a larger one is not asked for; its body is then
        read in pieces of at most OBJECT_READ_BYTES and counted, and the read
        ends at the first piece past `max_bytes`. (True, the bytes) where `path` is None; where
        it is a path, each piece is written to that file and (True, the count
        of bytes) answered, the file removed where the read does not end
        whole. (False, why) otherwise, `why` a text with no ':' that follows
        the object's name: an object or bucket not there, a size or a body
        past the bound, a body shorter than its size. Any other S3 error
        past the restarts' cap (restart_etny_swift_stream_and_reconnect),
        which says nothing of the object, and any other exception of the
        client is raised."""
        self._left("read of an object")
        response = None
        try:
            bound = math.inf if max_bytes is None else max_bytes
            size = self.client.stat_object(bucket_name, file_name).size
            if size > bound:
                return False, f"holds {size} bytes, more than {max_bytes}"
            response = self.client.get_object(bucket_name, file_name)
            count, pieces = 0, []
            with (open(path, 'wb') if path is not None else contextlib.nullcontext()) as sink:
                for piece in response.stream(amt=OBJECT_READ_BYTES):
                    count += len(piece)
                    if count > bound:
                        break
                    if sink is None:
                        pieces.append(piece)
                    else:
                        sink.write(piece)
            if count > bound or count != size:
                if path is not None:
                    os.remove(path)
                return False, (f"holds more than {max_bytes} bytes" if count > bound
                               else f"holds {count} bytes, not the {size} its size states")
            return True, (b''.join(pieces) if path is None else count)
        except S3Error as err:
            if path is not None and os.path.exists(path):
                os.remove(path)
            if getattr(err, 'code', '') in ('NoSuchKey', 'NoSuchBucket'):
                return False, "is not in the bucket"
            if self.restart_etny_swift_stream_and_reconnect():
                return self.read_object(bucket_name, file_name, max_bytes, path)
            raise
        except Exception:
            if path is not None and os.path.exists(path):
                os.remove(path)
            raise
        finally:
            if response is not None:
                response.close()
                response.release_conn()

    @one_call
    def put_file_content(self, bucket_name: str, object_name: str, object_path: str,
                         object_data: object = None) -> (bool, str):
        self._left("upload")
        try:
            if object_data is not None:
                self.client.put_object(bucket_name,
                                       object_name,
                                       object_data,
                                       len(object_data.getbuffer()),
                                       num_parallel_uploads=STORE_PARALLEL_UPLOADS)
            else:
                object_stat = os.stat(object_path)
                with open(object_path, 'rb') as file_data:
                    self.client.put_object(bucket_name,
                                           object_name,
                                           file_data,
                                           object_stat.st_size,
                                           num_parallel_uploads=STORE_PARALLEL_UPLOADS)
        except S3Error as err:
            if self.restart_etny_swift_stream_and_reconnect():
                return self.put_file_content(bucket_name, object_name, object_path, object_data)
            else:
                return False, err

        return True, f"{object_name} is successfully uploaded to bucket {bucket_name}."

    @one_call
    def object_size(self, bucket_name: str, object_name: str):
        """The size of the object `object_name` of `bucket_name` as the store
        states it (stat_object); None where the store answers that the
        object or the bucket is not there. Any other S3 error restarts the
        store and the read is made again
        (restart_etny_swift_stream_and_reconnect), and past the restarts' cap
        it is raised, as any other exception of the client is."""
        self._left("read of an object's size")
        try:
            return int(self.client.stat_object(bucket_name, object_name).size)
        except S3Error as err:
            if getattr(err, 'code', '') in ('NoSuchKey', 'NoSuchBucket'):
                return None
            if self.restart_etny_swift_stream_and_reconnect():
                return self.object_size(bucket_name, object_name)
            raise

    @one_call
    def object_names(self, bucket_name: str, prefix: str, limit: int):
        """The names of the objects of `bucket_name` that begin with
        `prefix`, at most `limit`, in the store's order (ascending), from its
        listing (list_objects, recursive); none where the store answers that
        no bucket of the name exists. Any other S3 error restarts the store
        and the listing is made again (restart_etny_swift_stream_and_reconnect),
        and past the restarts' cap it is raised, as any other exception of
        the client is."""
        self._left("listing of a bucket")
        names = []
        try:
            for entry in self.client.list_objects(bucket_name, prefix=prefix, recursive=True):
                if len(names) >= limit:
                    break
                names.append(entry.object_name)
        except S3Error as err:
            if getattr(err, 'code', '') == 'NoSuchBucket':
                return []
            if self.restart_etny_swift_stream_and_reconnect():
                return self.object_names(bucket_name, prefix, limit)
            raise
        return names

    @one_call
    def is_object_in_bucket(self, bucket_name: str, object_name: str) -> (bool, str):
        """(True, a text) where the store holds the object `object_name` of
        `bucket_name`, (False, a text) where it answers that the object or
        the bucket is not there. Any other S3 error restarts the store and
        the look is made again (restart_etny_swift_stream_and_reconnect), and
        past the restarts' cap it is raised, as any other exception of the
        client is."""
        try:
            self.client.stat_object(bucket_name, object_name)
            return True, f"{object_name} exists in {bucket_name}."
        except S3Error as err:
            # NoSuchKey is the object missing, NoSuchBucket the bucket: neither
            # is a service fault, so neither restarts MinIO.
            if err.code in ("NoSuchKey", "NoSuchBucket"):
                return False, f"{object_name} does not exist in {bucket_name}."

            if self.restart_etny_swift_stream_and_reconnect():
                return self.is_object_in_bucket(bucket_name, object_name)
            raise
