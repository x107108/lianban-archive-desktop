import io
from hashlib import md5
from pathlib import Path
from struct import pack, unpack_from
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile
import zlib

import historical_free_float as history
import tdx_report_files as tdx


DAY = "2026-11-26"


def packet(chunk, compressed=False):
    raw = pack("<I", len(chunk)) + chunk
    body = zlib.compress(raw) if compressed else raw
    return bytes(12) + pack("<HH", len(body), len(raw)) + body


class Peer:
    def __init__(self, body):
        self.body = io.BytesIO(body)
        self.requests = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def settimeout(self, _):
        pass

    def recv(self, count):
        return self.body.read(min(count, 8))

    def sendall(self, payload):
        self.requests.append(payload)


def report(filename, rows, date=None):
    name = Path(filename).stem
    count, record_size = len(rows), 314 * 4
    data_start = history.ARCHIVE_HEADER.size + history.STOCK_INDEX.size * count
    header = history.ARCHIVE_HEADER.pack(1, date or int(name[4:]), count, 0, record_size, 0)
    records, indices = bytearray(record_size * count), bytearray()
    for index, (code, ordinary, free, announced) in enumerate(rows):
        offset = index * record_size
        indices.extend(history.STOCK_INDEX.pack(code.encode("ascii"), b"\x00", data_start + offset))
        for field, value in zip((238, 265, 313), (ordinary, free, announced)):
            history.FIELD.pack_into(records, offset + field * 4, value)
    content = io.BytesIO()
    with ZipFile(content, mode="w") as zip_file:
        zip_file.writestr(name + ".dat", header + indices + records)
    return content.getvalue()


def manifest(reports):
    return "\r\n".join(f"{name},{md5(raw).hexdigest()},{len(raw)}" for name, raw in reports.items()).encode("ascii")


class ReportTransportTests(unittest.TestCase):
    def test_fetches_partial_reads_and_uses_next_offset(self):
        chunk = b"x" * 140
        peer = Peer(packet(b"head") + packet(chunk, compressed=True) + packet(b""))
        with patch.object(tdx.socket, "create_connection", return_value=peer) as connect:
            self.assertEqual(tdx.download_report("source", "tdxfin/gpcw.txt", monotonic() + 5, 144), b"head" + chunk)
        self.assertEqual(connect.call_args.args, (("source", 7709),))
        commands = [unpack_from("<HII100s", frame, 10) for frame in peer.requests]
        self.assertEqual(commands, [(0x06B9, offset, 30000, b"tdxfin/gpcw.txt".ljust(100, b"\x00"))
                                    for offset in (0, 4, 144)])

    def test_rejects_truncated_size_and_retries_an_alternate_host(self):
        with patch.object(tdx.socket, "create_connection", return_value=Peer(packet(b"large"))):
            with self.assertRaisesRegex(ValueError, "size limit"):
                tdx.download_report("source", "zhb.zip", monotonic() + 5, 4)
        with patch.object(tdx.socket, "create_connection", return_value=Peer(packet(b"partial")[:-2])):
            with self.assertRaisesRegex(OSError, "connection closed"):
                tdx.download_report("source", "zhb.zip", monotonic() + 5, 30)
        peer = Peer(packet(b"file") + packet(b""))
        with patch.object(tdx.socket, "create_connection", side_effect=[TimeoutError(), peer]) as connect:
            self.assertEqual(tdx.download_public_report("zhb.zip", monotonic() + 5, 30), b"file")
        self.assertEqual([call.args[0][0] for call in connect.call_args_list], list(tdx.CALCULATOR_HOSTS))


class HistoricalFreeFloatReportTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).parent / "test-data" / ("tdx-report-" + uuid4().hex)
        root.mkdir(parents=True)
        self.archive = root / "archive.sqlite3"

    def test_reports_are_checked_before_selection_and_reused(self):
        rows = [(f"00000{index}", 1000, 200, 261020) for index in range(1, 5)]
        rows[1] = ("000002", 1000, 250, 261127)
        rows[3] = ("000004", 1000, 200, 261399)
        reports = {
            "gpcw20261231.zip": b"future report never requested",
            "gpcw20260930.zip": report("gpcw20260930.zip", rows),
            "gpcw20260630.zip": report("gpcw20260630.zip", [
                ("000002", 1000, 300, 260828), ("000003", 1500, 200, 260828),
            ]),
        }
        quotes = [{"SECUCODE": code + ".SZ", "TRADE_DATE": DAY + " 00:00:00", "CLOSE_PRICE": 10,
                   "FREE_SHARES_A": 1500 if code == "000003" else 1000} for code, *_ in rows]
        stocks = [{"code": code, "close": 10} for code, *_ in rows]
        response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: {
            "success": True, "result": {"pages": 1, "count": len(quotes), "data": quotes}
        })

        def download(path, _, max_bytes):
            raw = manifest(reports) if path == "tdxfin/gpcw.txt" else reports[path.removeprefix("tdxfin/")]
            self.assertLessEqual(len(raw), max_bytes)
            return raw

        with patch.object(history, "download_public_report", side_effect=download) as fetch, \
                patch.object(history.requests, "get", return_value=response):
            shares, unavailable = history.fetch(self.archive, DAY, stocks)
            self.assertEqual((shares["000001"]["date"], shares["000001"]["shares_10k"]), ("2026-09-30", .02))
            self.assertEqual((shares["000002"]["date"], shares["000002"]["announced_date"]), ("2026-06-30", "2026-08-28"))
            self.assertEqual(unavailable, {"000003": "报告期后流通股本已变化", "000004": "缺少当时已公告的自由流通股本"})
            self.assertEqual(history.fetch(self.archive, DAY, stocks), (shares, unavailable))
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [
            "tdxfin/gpcw.txt", "tdxfin/gpcw20260930.zip", "tdxfin/gpcw20260630.zip", "tdxfin/gpcw.txt",
        ])

    def test_ignores_wrong_report_date_and_rejects_bad_checksum(self):
        filename = "gpcw20260930.zip"
        rows = [("000001", 1000, 200, 261020)]
        with self.assertRaisesRegex(ValueError, "日期或记录布局"):
            list(history._report_values(filename, report(filename, rows, date=20260630), {"000001"}))
        valid = report(filename, rows)
        response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: {
            "success": True, "result": {"pages": 1, "count": 1, "data": [
                {"SECUCODE": "000001.SZ", "TRADE_DATE": DAY, "CLOSE_PRICE": 10, "FREE_SHARES_A": 1000},
            ]},
        })
        with patch.object(history, "download_public_report", side_effect=[manifest({filename: valid}), b"corrupt"]), \
                patch.object(history.requests, "get", return_value=response):
            with self.assertRaisesRegex(ValueError, "校验值"):
                history.fetch(self.archive, DAY, [{"code": "000001", "close": 10}])
        self.assertFalse((self.archive.parent / "free_float_financial" / filename).exists())


if __name__ == "__main__":
    unittest.main()
