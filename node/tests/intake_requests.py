"""One HTTP request to the payload intake's handler (the class
ipfs_intake.PayloadIntake.start serves with), driven over a connection held
in memory: the handler reads the request from it and writes its answer to
it, and no socket connects to anything; and one upload through the
function the handler calls (PayloadIntake.upload), its body in memory."""
import io

from ipfs_intake import OWNER_SIGNATURE_HEADER


class Reader(io.BytesIO):
    """The request's bytes as the handler reads them; what it leaves unread
    stays readable after the handler closes it."""

    def close(self):
        pass


class Connection:
    """The connection the handler is given: makefile('rb') reads the
    request, sendall keeps the answer."""

    def __init__(self, request):
        self.reader = Reader(request)
        self.sent = bytearray()

    def makefile(self, mode, *args, **kwargs):
        assert "r" in mode, mode
        return self.reader

    def sendall(self, data):
        self.sent += data

    def settimeout(self, seconds):
        self.timeout = seconds

    def shutdown(self, how):
        self.shut = how


def post(intake, network, request_id, cid, body, signature=None, reader=None):
    """(status, json answer) of PayloadIntake.upload, the function the
    handler calls, for one POST to /payload/<network>/<request_id>/<cid>
    whose Content-Length is the length of `body` and whose body is read from
    `reader`, `body` in memory by default; with the owner's `signature`
    (OWNER_SIGNATURE_HEADER) where it is given."""
    headers = {"Content-Length": str(len(body))}
    if signature is not None:
        headers[OWNER_SIGNATURE_HEADER] = signature
    return intake.upload(f"/payload/{network}/{request_id}/{cid}", headers,
                         io.BytesIO(body) if reader is None else reader)


def request(intake, method, path, headers=None, body=b""):
    """(status, {header in lower case: value}, body of the answer, bytes of
    the request the handler did not read) of one request `method` `path`
    with `headers` and `body` to the handler of the started intake
    `intake`."""
    lines = [f"{method} {path} HTTP/1.1", "Host: intake"] + [f"{k}: {v}" for k, v in (headers or {}).items()]
    connection = Connection(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body)
    intake._server.RequestHandlerClass(connection, ("127.0.0.1", 1), intake._server)
    head, _, data = bytes(connection.sent).partition(b"\r\n\r\n")
    status_line, *header_lines = head.decode("latin-1").split("\r\n")
    answer_headers = {name.lower(): value for name, value in (line.split(": ", 1) for line in header_lines)}
    return int(status_line.split()[1]), answer_headers, data, connection.reader.read()
