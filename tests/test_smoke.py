"""Lightweight regression & contract tests for AnchorRAG (stdlib unittest only)."""
from __future__ import annotations

import pathlib
import py_compile
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class TestRepositoryIntegrity(unittest.TestCase):
    def test_all_python_files_compile(self):
        py_files = sorted(ROOT.glob('*.py'))
        for folder in ('scripts', 'installer', 'tests', 'benchmarks'):
            py_files.extend(sorted((ROOT / folder).rglob('*.py')))
        self.assertGreaterEqual(len(py_files), 25)
        for path in py_files:
            py_compile.compile(str(path), doraise=True)

    def test_no_hardcoded_private_paths(self):
        forbidden = (r'D:\coding\SRTP', r'C:\Users\Ruijia', 'sk-')
        for path in ROOT.rglob('*'):
            if not path.is_file() or path.suffix not in ('.py', '.js', '.css', '.html', '.md', '.bat', '.ps1', '.json'):
                continue
            if any(part in ('.git', '__pycache__', 'tests', 'node_modules', '.venv', 'Background', 'dist', 'runtime') for part in path.relative_to(ROOT).parts):
                continue
            text = path.read_text(encoding='utf-8', errors='ignore')
            for needle in forbidden:
                if needle in text:
                    self.fail(f'Found forbidden string {needle!r} in {path}')

    def test_version_file_matches_dbcore(self):
        import dbcore

        ver_text = (ROOT / 'VERSION').read_text('utf-8').strip()
        self.assertRegex(ver_text, r'^\d+\.\d+\.\d+$')
        self.assertEqual(dbcore.APP_VERSION, ver_text)


class TestPureLogic(unittest.TestCase):
    def test_dbcore_atomic_and_json(self):
        import dbcore

        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp) / 'sample.json'
            dbcore.write_json(p, {'ok': True, 'v': dbcore.APP_VERSION})
            loaded = dbcore.read_json(p)
            self.assertEqual(loaded, {'ok': True, 'v': dbcore.APP_VERSION})

    def test_structure_parse_and_render_roundtrip(self):
        try:
            import structure
        except ImportError:
            self.skipTest('optional runtime deps not installed')

        sample = '- 第一章 概述\n  - 核心概念\n  - 适用条件\n- 第二章 推导'
        nodes, issues = structure.parse(sample)
        self.assertEqual(issues, [])
        self.assertEqual(len(nodes), 4)
        self.assertEqual(structure.render(nodes), sample)

    def test_lite_risk_power_and_conflict(self):
        import lite_risk

        self.assertTrue(lite_risk.same('10⁻⁵', '10^{-5}'))
        self.assertEqual(lite_risk.conflict('1.0×10^{-5}', '1.0×10^{-4}'), '数量级')
        self.assertEqual(lite_risk.conflict('5mol/L', '5g/L'), '')
        self.assertEqual(lite_risk.conflict('5m', '5cm'), '单位')

    def test_rounds_static_anomalies(self):
        try:
            import rounds
        except ImportError:
            self.skipTest('optional runtime deps not installed')

        self.assertTrue(rounds.static_anomalies(''))
        self.assertIn('存在未读区域', rounds.static_anomalies('这是一段正常的教学正文，但是此处[不清]需要核对。'))
        self.assertEqual(rounds.static_anomalies('- 能量守恒定律\n  - 在孤立系统中总能量保持不变。'), [])

    def test_media_fetch_url_ssrf_guard(self):
        try:
            import media_fetch
        except ImportError:
            self.skipTest('optional runtime deps not installed')

        self.assertEqual(media_fetch.check_url('https://example.com/video'), 'https://example.com/video')
        for bad in ('ftp://example.com/a', 'http://127.0.0.1:8080/x', 'http://localhost/test', 'http://192.168.1.1/a'):
            with self.assertRaises(ValueError):
                media_fetch.check_url(bad)

    def test_update_version_comparison_and_url_guard(self):
        try:
            import control
        except ImportError:
            self.skipTest('optional runtime deps not installed')

        self.assertGreater(control._parse_ver('v1.2.0'), control._parse_ver('1.1.0'))
        self.assertGreater(control._parse_ver('1.1.1'), control._parse_ver('1.1.0'))
        self.assertEqual(control._parse_ver('v1.1.0'), control._parse_ver('1.1.0'))
        with self.assertRaises(ValueError):
            control.dispatch('openRelease', {'url': 'https://evil.example.com/phish'})

    def test_mcp_clients_unified_render_and_install(self):
        import json
        import mcp_clients as mc

        yml = mc.render_dsh_yaml(ROOT)
        self.assertIn("@deepseek-ai/dsh-mcp-client", yml)
        self.assertIn("serverName: local_rag", yml)
        self.assertIn("transport: stdio", yml)

        std = json.loads(mc.render_standard_json(ROOT))
        self.assertIn('local_rag', std['mcpServers'])

        with tempfile.TemporaryDirectory() as tmp:
            fake_dsh = pathlib.Path(tmp) / '.dsh'
            p1 = mc.install_dsh(ROOT, profile='', home_dir=fake_dsh)
            self.assertEqual(p1, fake_dsh / 'cordis.patch.yml')
            first = p1.read_text('utf-8')
            p1.write_text('# user custom\n' + first, encoding='utf-8')
            mc.install_dsh(ROOT, profile='', home_dir=fake_dsh)
            second = p1.read_text('utf-8')
            self.assertIn('# user custom', second)
            self.assertEqual(second.count('id: mcp-anchorrag'), 1)
            self.assertTrue(p1.with_suffix('.yml.bak').is_file())

            for client in ('antigravity', 'claude', 'cursor'):
                cfg_file = pathlib.Path(tmp) / f'{client}_mcp.json'
                cfg_file.write_text(json.dumps({'mcpServers': {'other': {'command': 'echo'}}}), encoding='utf-8')
                out = mc.install_json_client(client, ROOT, config_file=cfg_file)
                self.assertEqual(out, cfg_file)
                data = json.loads(cfg_file.read_text('utf-8'))
                self.assertIn('other', data['mcpServers'])
                self.assertIn('local_rag', data['mcpServers'])
                self.assertTrue(cfg_file.with_suffix('.json.bak').is_file())


class TestMcpContract(unittest.TestCase):
    def test_mcp_tool_names(self):
        try:
            from mcp.server.mcpserver import MCPServer
        except ImportError:
            self.skipTest('mcp package not installed in this environment')
        import library3
        import personal
        import rag
        import speech

        app = MCPServer('local_rag')
        app.tool()(speech.read_media)
        app.tool()(rag.search)
        app.tool()(library3.exposed(rag.original_image))
        app.tool()(library3.exposed(rag.video_frame))
        library3.register(app)
        personal.register(app)
        tools = sorted(app._tool_manager._tools.keys())
        expected = [
            'chapter_save', 'full_prepare', 'full_read', 'full_report', 'full_save',
            'full_start', 'full_status', 'get_style', 'guide_save', 'library',
            'local_check', 'memory_delete', 'memory_get', 'memory_list', 'memory_save',
            'memory_update', 'original_image', 'page_image', 'practice', 'read_media', 'read_pages',
            'recall', 'revisit', 'save_batch', 'save_visual_check', 'search', 'summary_check', 'summary_plan', 'verify_facts', 'video_frame',
        ]
        self.assertEqual(tools, expected)


if __name__ == '__main__':
    unittest.main()
