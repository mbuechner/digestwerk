import json
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

from server import Handler, ThreadingHTTPServer


class HttpTest(unittest.TestCase):
    def test_routes(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}"
                local = build_opener(ProxyHandler({})).open
                with local(url + "/health/ready", timeout=3) as reply:
                    self.assertTrue(json.load(reply)["ready"])
                with local(url, timeout=3) as reply:
                    self.assertEqual(json.load(reply)["host"], "xn--bcher-kva.de")
                with self.assertRaises(HTTPError) as error:
                    local(url + "/missing", timeout=3)
                self.assertEqual(error.exception.code, 404)
                error.exception.close()
            finally:
                server.shutdown()
                worker.join()
