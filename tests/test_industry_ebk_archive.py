import io
import json
import unittest
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from urllib.parse import unquote
from unittest.mock import patch
from zipfile import ZipFile

import app


class IndustryEbkArchiveTests(unittest.TestCase):
    def test_directory_export_requires_local_origin_and_uses_configured_root(self):
        route = app.EBK_EXPORT_ROUTE + "/directory"
        files = [{"name": "算力.ebk", "content": "0002197\r\n"}]
        payload = {"date": "2026-12-02", "files": files, "clear_history": False, "directory": "ignored"}
        with app.ThreadingHTTPServer(("127.0.0.1", 0), app.LocalHandler) as server:
            server.ebk_directory, server.ebk_config = Path("configured"), Path("config/settings.json")
            def post(body, origin=None):
                worker = Thread(target=server.handle_request)
                worker.start()
                client = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                headers = {"Content-Type": "application/json"}
                if origin:
                    headers["Origin"] = origin
                try:
                    client.request("POST", route, json.dumps(body), headers)
                    response = client.getresponse()
                    return response.status, json.loads(response.read())
                finally:
                    client.close()
                    worker.join(5)

            with patch("industry_ebk_files.save_export", return_value={"count": 1, "directory": "result"}) as save:
                self.assertEqual(post(payload, "https://example.org")[0], 403)
                self.assertEqual(post(dict(payload, clear_history="false"))[0], 400)
                self.assertEqual(post(dict(payload, files=[dict(files[0], name="../other.ebk")]))[0], 400)
                save.assert_not_called()
                self.assertEqual(post(payload), (200, {"count": 1, "directory": "result"}))
                save.assert_called_once_with(server.ebk_directory, payload["date"], files, False,
                                             state_dir=server.ebk_config.parent / ".lianban-ebk-history")

    def test_download_in_one_folder_and_preserve_ebk_bytes(self):
        folder = "2026-12-02-涨停板块"
        files = [{"name": "算力.ebk", "content": "0002197\r\n1603030\r\n"},
                 {"name": "AI应用.ebk", "content": "0002197\r\n"}]
        with app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler) as server:
            thread = Thread(target=server.handle_request)
            thread.start()
            client = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                client.request("POST", "/api/export/industry-ebk", json.dumps({"folder": folder, "files": files}),
                               {"Content-Type": "application/json"})
                response = client.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.getheader("Content-Type"), "application/zip")
                self.assertIn(folder + ".zip", unquote(response.getheader("Content-Disposition")))
                with ZipFile(io.BytesIO(response.read())) as archive:
                    self.assertEqual(archive.namelist(), [folder + "/" + item["name"] for item in files])
                    for item in files:
                        self.assertEqual(archive.read(folder + "/" + item["name"]), item["content"].encode("ascii"))
            finally:
                client.close()
                thread.join(5)

    def test_reject_invalid_inputs(self):
        item = {"name": "算力.ebk", "content": "0002197\r\n"}
        for folder, files in [
            ("..", [item]), ("板块", []), ("板块", [dict(item, name="路径/算力.ebk")]),
            ("板块", [dict(item, name="..\\算力.ebk")]), ("板块", [dict(item, name="NUL.ebk")]),
            ("板块", [item, dict(item, name="算力.EBK")]), ("板块", [dict(item, content="自选股名称")]),
        ]:
            with self.subTest(folder=folder, files=files), self.assertRaises(ValueError):
                app.industry_ebk_archive({"folder": folder, "files": files})
