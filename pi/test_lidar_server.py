"""Broadcaster 的單元測試。執行：python -m unittest test_lidar_server -v"""

import socket
import time
import unittest

from lidar_server import Broadcaster


def wait_until(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


class BroadcasterTest(unittest.TestCase):
    def setUp(self):
        self.clients = []

    def tearDown(self):
        for c in self.clients:
            c.close()

    def connect(self, server):
        c = socket.create_connection(server.address, timeout=2)
        self.clients.append(c)
        return c

    def test_prune_removes_closed_clients_without_sending(self):
        # 光達斷線期間沒有資料可送，Godot 逾時重連留下的舊連線也要清掉
        server = Broadcaster("127.0.0.1", 0)
        gone = self.connect(server)
        self.connect(server)
        self.assertTrue(wait_until(lambda: server.client_count() == 2))

        gone.close()
        self.assertTrue(wait_until(lambda: (server.prune(), server.client_count())[1] == 1))

    def test_prune_keeps_open_clients(self):
        server = Broadcaster("127.0.0.1", 0)
        self.connect(server)
        self.assertTrue(wait_until(lambda: server.client_count() == 1))
        server.prune()
        self.assertEqual(server.client_count(), 1)

    @unittest.skipUnless(socket.has_dualstack_ipv6(), "系統不支援 IPv4／IPv6 雙協定堆疊")
    def test_dualstack_host_accepts_ipv4_and_ipv6(self):
        # 651d.local 會先解析成 IPv6；只聽 IPv4 的話第一次連線會被拒
        server = Broadcaster("::", 0)
        port = server.address[1]
        self.clients.append(socket.create_connection(("127.0.0.1", port), timeout=2))
        self.clients.append(socket.create_connection(("::1", port), timeout=2))
        self.assertTrue(wait_until(lambda: server.client_count() == 2))

    def test_accept_loop_survives_os_error(self):
        # 檔案描述元用完（EMFILE）時 accept 會丟 OSError，執行緒不能就此結束
        class FlakyBroadcaster(Broadcaster):
            ACCEPT_RETRY_SEC = 0.05
            failures = 1

            def _accept(self):
                if self.failures:
                    self.failures -= 1
                    raise OSError(24, "Too many open files")
                return super()._accept()

        server = FlakyBroadcaster("127.0.0.1", 0)
        self.connect(server)
        self.assertTrue(wait_until(lambda: server.client_count() == 1))


if __name__ == "__main__":
    unittest.main()
