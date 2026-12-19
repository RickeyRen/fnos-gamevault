"""manifest 里飞牛审核要求的字段。"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ManifestTest(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "manifest"), encoding="utf-8") as f:
            self.text = f.read()

    def field(self, key):
        m = re.search(rf"^{key}\s*=\s*(.+?)\s*$", self.text, re.M)
        return m.group(1) if m else None

    def test_os_min_version_covers_gateway(self):
        # 应用走统一网关（app/ui/config 里的 gatewayPrefix / gatewaySocket），
        # 审核要求 os_min_version >= 1.1.3100（2.9.4 因缺这个字段被驳回）
        v = self.field("os_min_version")
        self.assertIsNotNone(v, "manifest 缺 os_min_version")
        self.assertGreaterEqual(tuple(int(x) for x in v.split(".")), (1, 1, 3100))

    def test_universal_package(self):
        self.assertEqual(self.field("platform"), "all")


if __name__ == "__main__":
    unittest.main()
