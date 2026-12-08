# -*- coding: utf-8 -*-
"""落库行尾（sync_to_vault.detect_vault_eol / create_note）回归测试。

背景（pitfalls #69）：`create_note()` 曾经写死 `newline="\\n"`，注释还写着
「vault 既有笔记统一 LF」。但 2026-11-06 实测本机 vault：63 篇 CRLF、8 篇 LF ——
Obsidian 在 Windows 上保存的笔记是 CRLF，而被 update_index 反复重写过的索引页是 LF。
结果新落库的笔记与全库不一致，`git diff` / OneDrive 版本比对时整篇都算改动。

现在的行为是**探测已有笔记的主流行尾并跟随**，而不是写死也不是猜。
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "scripts"))

try:
    import sync_to_vault as sv  # noqa: E402
except ImportError as e:
    sv = None
    _skip_reason = str(e)


@unittest.skipIf(sv is None, "sync_to_vault 依赖未安装")
class EolFollowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp.name)
        (self.vault / ".obsidian").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _seed(self, eol, n=3):
        for i in range(n):
            (self.vault / ("note%d.md" % i)).write_bytes(
                ("第一行" + eol + "第二行" + eol).encode("utf-8"))

    def _written(self):
        p = sv.create_note(self.vault, "新笔记", "正文第一段\n\n正文第二段\n", tags=["类型/技术教程"])
        return p.read_bytes()

    def test_crlf_vault_gets_crlf(self):
        self._seed("\r\n")
        data = self._written()
        self.assertGreater(data.count(b"\r\n"), 0)
        self.assertEqual(0, data.count(b"\n") - data.count(b"\r\n"), "不应残留裸 LF")
        self.assertNotIn(b"\r\r\n", data, "不能出现二次转义")

    def test_lf_vault_gets_lf(self):
        self._seed("\n")
        data = self._written()
        self.assertEqual(0, data.count(b"\r\n"), "纯 LF 库里不应出现 CRLF")
        self.assertGreater(data.count(b"\n"), 0)

    def test_empty_vault_defaults_to_crlf(self):
        """一个样本都没有时按 Windows 惯例取 CRLF。"""
        data = self._written()
        self.assertGreater(data.count(b"\r\n"), 0)
        self.assertNotIn(b"\r\r\n", data)

    def test_dot_dirs_are_ignored(self):
        """.obsidian/ 下的 .md（插件缓存等）不参与投票。"""
        self._seed("\r\n")
        for i in range(10):
            (self.vault / ".obsidian" / ("cache%d.md" % i)).write_bytes(b"a\nb\nc\n")
        self.assertEqual("\r\n", sv.detect_vault_eol(self.vault))

    def test_mixed_content_is_normalized(self):
        """content 里已经混了 \\r\\n 时不能变成 \\r\\r\\n。"""
        self._seed("\r\n")
        p = sv.create_note(self.vault, "混合", "甲\r\n乙\n丙\n")
        data = p.read_bytes()
        self.assertNotIn(b"\r\r\n", data)


@unittest.skipIf(sv is None, "sync_to_vault 依赖未安装")
class CliEolTest(unittest.TestCase):
    """走**命令行主流程**验证行尾，而不是只调 create_note()。

    这条是补漏：`create_note()` 改成跟随 vault 之后，主流程里还留着上一版
    「写死 LF」时代的兜底归一化 —— 它紧跟着把刚写好的 CRLF 又改回 LF。
    单测全绿（只测 create_note），真机落库却是 LF；2026-11-06 落【030】时才发现。
    教训：**同一件事有两处实现时，测试必须覆盖真正上线的那个入口**。
    """

    FRONT = ("---\ncreated: '2026-11-06T00:00:00'\n"
             "tags:\n- 主题/云原生/可观测性\n- 类型/趋势解读\n- 来源/微信公众号\n---\n\n")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.vault = root / "vault"
        self.sub = self.vault / "【15】公众号"
        self.sub.mkdir(parents=True)
        (self.vault / ".obsidian").mkdir()
        for i in range(3):                      # 全库 CRLF
            (self.vault / ("n%d.md" % i)).write_bytes("甲\r\n乙\r\n".encode("utf-8"))

        self.base = root / "output"
        d = self.base / "测试标题"
        d.mkdir(parents=True)
        (d / "测试标题.obsidian.md").write_text(
            self.FRONT + "# 测试标题\n\n## 一节\n\n正文一段。\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_cli_writes_crlf_into_crlf_vault(self):
        script = os.path.join(HERE, "..", "..", "scripts", "sync_to_vault.py")
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        r = subprocess.run(
            [sys.executable, script, "测试标题",
             "--base", str(self.base), "--vault", str(self.vault),
             "--subfolder", "【15】公众号"],
            capture_output=True, text=True, encoding="utf-8", env=env)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)

        notes = list(self.sub.glob("【001】测试标题/*.md"))
        self.assertEqual(1, len(notes), "应落在 【001】测试标题/ 下：%s" % list(self.sub.iterdir()))
        data = notes[0].read_bytes()
        self.assertGreater(data.count(b"\r\n"), 0, "正文应跟随 vault 用 CRLF")
        self.assertEqual(0, data.count(b"\n") - data.count(b"\r\n"),
                         "不应残留裸 LF（主流程的兜底归一化会把它改回 LF）")
        self.assertNotIn(b"\r\r\n", data)

    def test_cli_follows_subfolder_not_whole_vault(self):
        """落库目录是 CRLF、其余目录是 LF 时，必须跟**落库目录**（pitfalls #75）。

        复现 2026-12-08 的真机分布：全库按行 LF 多（工作库/文档库那批），
        但【15】公众号里 31 篇 CRLF / 2 篇 LF。扫全库会投出 LF，写出来的笔记与
        同目录邻居整篇不一致 —— 探测范围必须是新笔记真正的邻居。
        """
        root = Path(self.tmp.name)
        vault = root / "vault2"
        sub = vault / "【15】公众号"
        sub.mkdir(parents=True)
        (vault / ".obsidian").mkdir()
        # 落库目录：CRLF（少量）
        for i in range(2):
            (sub / ("pub%d.md" % i)).write_bytes("甲\r\n乙\r\n".encode("utf-8"))
        # 其余目录：LF，且**行数明显占多数**（模拟工作库/文档库那批）
        # 注意不能是平票：旧代码 `crlf >= lf` 平票会投 CRLF，那样测不出 bug。
        for i in range(10):
            (vault / ("other%d.md" % i)).write_bytes(
                "甲\n乙\n丙\n丁\n戊\n己\n".encode("utf-8"))

        base = root / "output2"
        d = base / "测试标题"
        d.mkdir(parents=True)
        (d / "测试标题.obsidian.md").write_text(
            self.FRONT + "# 测试标题\n\n## 一节\n\n正文一段。\n", encoding="utf-8")

        script = os.path.join(HERE, "..", "..", "scripts", "sync_to_vault.py")
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        r = subprocess.run(
            [sys.executable, script, "测试标题",
             "--base", str(base), "--vault", str(vault),
             "--subfolder", "【15】公众号"],
            capture_output=True, text=True, encoding="utf-8", env=env)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)

        notes = list(sub.glob("【001】测试标题/*.md"))
        self.assertEqual(1, len(notes), "应落在 【001】测试标题/ 下：%s" % list(sub.iterdir()))
        data = notes[0].read_bytes()
        self.assertGreater(data.count(b"\r\n"), 0, "应跟随落库目录的 CRLF，而不是全库的 LF")
        self.assertEqual(0, data.count(b"\n") - data.count(b"\r\n"), "不应残留裸 LF")
        self.assertNotIn(b"\r\r\n", data)

    def test_cli_first_note_in_empty_subfolder_falls_back_to_vault(self):
        """落库目录还没有任何 .md（首篇）时，回落到全库探测，不至于没样本就瞎猜。"""
        root = Path(self.tmp.name)
        vault = root / "vault3"
        sub = vault / "【15】公众号"
        sub.mkdir(parents=True)
        (vault / ".obsidian").mkdir()
        for i in range(3):
            (vault / ("n%d.md" % i)).write_bytes("甲\r\n乙\r\n".encode("utf-8"))

        base = root / "output3"
        d = base / "测试标题"
        d.mkdir(parents=True)
        (d / "测试标题.obsidian.md").write_text(
            self.FRONT + "# 测试标题\n\n## 一节\n\n正文一段。\n", encoding="utf-8")

        script = os.path.join(HERE, "..", "..", "scripts", "sync_to_vault.py")
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        r = subprocess.run(
            [sys.executable, script, "测试标题",
             "--base", str(base), "--vault", str(vault),
             "--subfolder", "【15】公众号"],
            capture_output=True, text=True, encoding="utf-8", env=env)
        self.assertEqual(0, r.returncode, r.stdout + r.stderr)

        notes = list(sub.glob("【001】测试标题/*.md"))
        self.assertEqual(1, len(notes))
        data = notes[0].read_bytes()
        self.assertGreater(data.count(b"\r\n"), 0, "应回落到全库的 CRLF")
        self.assertNotIn(b"\r\r\n", data)


@unittest.skipIf(sv is None, "sync_to_vault 依赖未安装")
class DetectNoteEolTest(unittest.TestCase):
    """`detect_note_eol()` 的范围语义：只看落库目录，样本不足才回落全库。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp.name)
        (self.vault / "【15】公众号").mkdir(parents=True)
        (self.vault / ".obsidian").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_subfolder_wins_over_vault(self):
        (self.vault / "【15】公众号" / "a.md").write_bytes("甲\r\n乙\r\n".encode("utf-8"))
        for i in range(10):
            (self.vault / ("lf%d.md" % i)).write_bytes(
                "甲\n乙\n丙\n丁\n戊\n己\n".encode("utf-8"))
        # 全库是 LF 多数，落库目录是 CRLF —— 必须跟落库目录
        self.assertEqual("\r\n", sv.detect_note_eol(self.vault, "【15】公众号/【001】x"))

    def test_empty_subfolder_falls_back(self):
        for i in range(3):
            (self.vault / ("lf%d.md" % i)).write_bytes("甲\n乙\n".encode("utf-8"))
        self.assertEqual("\n", sv.detect_note_eol(self.vault, "【15】公众号/【001】x"))

    def test_no_folder_falls_back_to_vault(self):
        (self.vault / "【15】公众号" / "a.md").write_bytes("甲\r\n乙\r\n".encode("utf-8"))
        for i in range(10):
            (self.vault / ("lf%d.md" % i)).write_bytes(
                "甲\n乙\n丙\n丁\n戊\n己\n".encode("utf-8"))
        self.assertEqual("\n", sv.detect_note_eol(self.vault))

    def test_dot_dirs_still_ignored(self):
        (self.vault / "【15】公众号" / "a.md").write_bytes("甲\r\n乙\r\n".encode("utf-8"))
        for i in range(10):
            (self.vault / ".obsidian" / ("c%d.md" % i)).write_bytes(b"a\nb\nc\n")
        self.assertEqual("\r\n", sv.detect_note_eol(self.vault, "【15】公众号/【001】x"))


if __name__ == "__main__":
    unittest.main()
