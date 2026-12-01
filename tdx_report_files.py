"""Read public statistics and financial archive files from the Tongdaxin calculator."""
import socket
import struct
import time
import zlib


CALCULATOR_HOSTS = ("calc.tdx.com.cn", "calc2.tdx.com.cn")
CHUNK_SIZE = 30000
REQUEST_PREFIX = bytes.fromhex("0c1234000000")


def _set_timeout(stream, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Tongdaxin report download timed out")
    stream.settimeout(min(3, remaining))


def _read_exact(stream, size, deadline):
    data = bytearray()
    while len(data) < size:
        _set_timeout(stream, deadline)
        chunk = stream.recv(size - len(data))
        if not chunk:
            raise OSError("Tongdaxin report connection closed")
        data.extend(chunk)
    return bytes(data)


def download_report(host, filename, deadline, max_bytes):
    """Use the same 0x06b9 file protocol as the dated statistics reader."""
    path = filename.encode("ascii")
    if not path or len(path) >= 100 or b"\x00" in path:
        raise ValueError("Invalid Tongdaxin report path")
    archive = bytearray()
    timeout = min(3, deadline - time.monotonic())
    if timeout <= 0:
        raise TimeoutError("Tongdaxin report download timed out")
    with socket.create_connection((host, 7709), timeout=timeout) as stream:
        while True:
            _set_timeout(stream, deadline)
            body = struct.pack("<HII100s", 0x06B9, len(archive), CHUNK_SIZE, path)
            stream.sendall(REQUEST_PREFIX + struct.pack("<HH", len(body), len(body)) + body)
            packed_size, raw_size = struct.unpack_from("<HH", _read_exact(stream, 16, deadline), 12)
            if not 4 <= raw_size <= CHUNK_SIZE + 4:
                raise ValueError("Invalid Tongdaxin report response size")
            payload = _read_exact(stream, packed_size, deadline)
            if packed_size != raw_size:
                try:
                    decoder = zlib.decompressobj()
                    payload = decoder.decompress(payload, raw_size + 1)
                except zlib.error as exc:
                    raise ValueError("Invalid Tongdaxin report compression") from exc
                if not decoder.eof or decoder.unused_data:
                    raise ValueError("Invalid Tongdaxin report compression")
            if len(payload) != raw_size:
                raise ValueError("Invalid Tongdaxin report response length")
            size = struct.unpack_from("<I", payload)[0]
            if size + 4 != raw_size:
                raise ValueError("Invalid Tongdaxin report chunk length")
            if not size:
                return bytes(archive)
            if len(archive) + size > max_bytes:
                raise ValueError("Tongdaxin report exceeds its size limit")
            archive.extend(payload[4:])


def download_public_report(filename, deadline, max_bytes):
    """Try the two configured public calculator hosts within one time limit."""
    for host in CALCULATOR_HOSTS:
        try:
            return download_report(host, filename, deadline, max_bytes)
        except (OSError, ValueError) as exc:
            error = exc
    raise error
