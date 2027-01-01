from minio import Minio
from minio.error import S3Error
import urllib3
from urllib3.exceptions import ConnectTimeoutError, NewConnectionError, ProtocolError
from urllib3.util import Retry, Timeout
from utils import DeadlinePassed, run_subprocess_status, time_left, waited, waits_ask
import contextlib
import functools
import math
import os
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
# How long `docker start etny-swift-stream` runs before its group is ended:
# the bound of the agent's docker commands that change a container (a chosen
# value; measured on docker 29.9.2, a removal by label took 0.65 s, `down`
# of three containers that take no SIGTERM 10.6 s).
OBJECT_STORE_START_SECONDS = 120


def object_store_up(logger, timeout=OBJECT_STORE_UP_SECONDS):
    """`docker-compose -f SWIFT_STREAM_COMPOSE up -d swift-stream`, in the
    environment of the store's compose (store_access.compose_environment),
    ended after `timeout` seconds (utils.run_subprocess_status); an exit code
    other than 0, and an end at `timeout`, are logged and decide nothing."""
    root = store_access.store_root(logger)
    code, _ = run_subprocess_status(['docker-compose', '-f', SWIFT_STREAM_COMPOSE, 'up', '-d', 'swift-stream'],
                                    timeout, logger, env=store_access.compose_environment(
                                        root, store_access.store_form(SWIFT_STREAM_COMPOSE, root)))
    if code is None:
        logger.warning(f"The object store's compose up was not started or was ended after {timeout} s")
    elif code != 0:
        logger.warning(f"The object store's compose up exited {code}")


# The time-out of a connection and of a read, and the retries, of each
# request of the store's client: the values minio 7.2.13 and 7.2.20 give the
# pool they make where none is given (Minio.__init__).
STORE_REQUEST_SECONDS = 300
STORE_RETRIES = Retry(total=5, backoff_factor=0.2, status_forcelist=[500, 502, 503, 504])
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
    STORE_RETRY_WAIT_SECONDS later for as long as the deadline lets it,
    every other answer is the request's; none is sent once the deadline has
    passed. The end there is raised as StoreNotReached where the store did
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

        object_store_up(self.logger)

        if not self.try_connect_minio():
            if not self.restart_etny_swift_stream_and_reconnect():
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
        try:
            self._connect_client()
            self.client.list_buckets()
            return True
        except S3Error as e:
            return False
        except Exception as e:
            return False

    def _calls(self):
        """The state of the calls of the service in this thread
        (threading.local): `depth`, how many calls of the service stand,
        `restarts`, the restarts the outermost of them made, and `deadline`,
        the thread's (within)."""
        return self.__dict__.setdefault('_call_state', threading.local())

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
            code, _ = run_subprocess_status(["docker", "start", "etny-swift-stream"],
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
