"""EVBench 首版单元测试：仅依赖标准库，可在 openEuler / Git Bash / CI 中运行。"""
import json
import tempfile
import unittest
from pathlib import Path

from evbench import diagnose, env_probe, report, score, workload


def _agg(workers, tput, cpu_util=0.9, sys_util=0.8, ctx=10.0, cv=0.01, repeats=3, minflt=5.0):
    return {
        "workers": workers, "repeats": repeats, "throughput_median": tput, "throughput_cv": cv,
        "cpu_util_median": cpu_util, "sys_cpu_util_median": sys_util, "ctx_per_image_median": ctx,
        "minflt_per_image_median": minflt, "wall_s_median": 1.0, "scaling_efficiency": None,
    }


class WorkloadTest(unittest.TestCase):
    def test_grayscale_known_values(self):
        # 2 像素：纯红、纯绿 -> BT.601 整数结果 76、150
        self.assertEqual(workload.grayscale_rgb(bytes([255, 0, 0, 0, 255, 0])), bytes([76, 150]))

    def test_ppm_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "a.ppm"
            workload.write_ppm(p, 4, 3, seed=7)
            w, h, pixels = workload.parse_ppm(p.read_bytes())
            self.assertEqual((w, h), (4, 3))
            self.assertEqual(len(pixels), 36)
            self.assertEqual(workload.process_ppm_gray(str(p)), workload.process_ppm_gray(str(p)))

    def test_dataset_reproducible(self):
        with tempfile.TemporaryDirectory() as tmp:
            m1 = workload.generate_dataset(Path(tmp) / "d1", count=2, width=16, height=12, seed=42)
            m2 = workload.generate_dataset(Path(tmp) / "d2", count=2, width=16, height=12, seed=42)
            self.assertEqual(m1["manifest_sha256"], m2["manifest_sha256"])
            self.assertEqual([f["sha256"] for f in m1["files"]], [f["sha256"] for f in m2["files"]])
            self.assertEqual(m1["image_count"], 2)


class EnvProbeTest(unittest.TestCase):
    def test_probe_returns_expected_structure(self):
        env = env_probe.probe()
        for key in ("schema_version", "captured_at", "os", "kernel", "cpu", "memory", "capabilities", "missing_sources"):
            self.assertIn(key, env)
        self.assertIsInstance(env["missing_sources"], list)
        self.assertIsInstance(env["os"]["is_openeuler"], bool)
        json.dumps(env)  # 必须可序列化


class DiagnoseTest(unittest.TestCase):
    def test_scheduling_bottleneck_detected(self):
        aggs = {1: _agg(1, 100.0, cpu_util=0.95, ctx=10.0), 4: _agg(4, 120.0, cpu_util=0.8, ctx=40.0)}
        d = diagnose.diagnose(aggs, rusage_supported=True)
        d4 = next(f for f in d["findings"] if f["id"] == "D4")
        self.assertEqual(d4["status"], "detected")
        self.assertEqual(d4["confidence"], "medium")
        self.assertEqual(d["primary_bottleneck"]["dimension"], "scheduling")

    def test_cpu_bound_with_good_scaling(self):
        aggs = {1: _agg(1, 100.0, cpu_util=0.95, ctx=10.0), 4: _agg(4, 380.0, cpu_util=0.9, ctx=11.0)}
        d = diagnose.diagnose(aggs, rusage_supported=True)
        d4 = next(f for f in d["findings"] if f["id"] == "D4")
        self.assertEqual(d4["status"], "not_detected")
        self.assertEqual(d["primary_bottleneck"]["dimension"], "cpu_compute")
        self.assertAlmostEqual(aggs[4]["throughput_median"] / (100.0 * 4), 0.95)

    def test_no_multi_worker_is_insufficient(self):
        d = diagnose.diagnose({1: _agg(1, 100.0)}, rusage_supported=True)
        d4 = next(f for f in d["findings"] if f["id"] == "D4")
        self.assertEqual(d4["status"], "insufficient_data")

    def test_unmeasured_dimensions_not_claimed(self):
        d = diagnose.diagnose({1: _agg(1, 100.0), 2: _agg(2, 180.0, ctx=10.0)}, rusage_supported=True)
        for fid in ("D2", "D3", "D5", "D6"):
            self.assertEqual(next(f for f in d["findings"] if f["id"] == fid)["status"], "insufficient_data")
        self.assertIn("not_measured", d["coverage"])


class ScoreAndReportTest(unittest.TestCase):
    def _env(self):
        return env_probe.probe()

    def test_quality_score_high_for_complete_experiment(self):
        env = self._env()
        config = {
            "workload_id": "W02", "dataset_manifest_sha256": "abc", "command": "python3 -m evbench run",
            "params": {"workers": [1, 2], "repeats": 3, "warmup": 1},
        }
        aggs = {1: _agg(1, 100.0), 2: _agg(2, 190.0)}
        raw = {"a": True, "b": True}
        repro = {"reproduce.sh": True, "dataset_manifest_sha256": True, "git_commit_known": True, "raw_files_present": True}
        s = score.quality_score(env, config, aggs, raw, repro, git_commit="deadbeef")
        self.assertGreaterEqual(s["total"], 75)
        self.assertIn(s["grade"], ("A", "B"))
        self.assertEqual(s["performance_score"]["status"], "not_calibrated")
        self.assertIsNone(s["performance_score"]["value"])

    def test_quality_score_penalizes_low_stability(self):
        env = self._env()
        config = {"workload_id": "W02", "dataset_manifest_sha256": "", "command": "", "params": {"workers": [1], "repeats": 1, "warmup": 0}}
        aggs = {1: _agg(1, 100.0, cv=0.5, repeats=1)}
        s = score.quality_score(env, config, aggs, {"a": False}, {"reproduce.sh": False}, git_commit="unknown")
        self.assertLess(s["total"], 60)
        self.assertEqual(s["grade"], "D")

    def test_report_renders_and_warns_on_non_openeuler(self):
        env = self._env()
        diag = diagnose.diagnose({1: _agg(1, 100.0), 2: _agg(2, 180.0, ctx=10.0)}, rusage_supported=True)
        config = {
            "experiment_id": "EXP-TEST", "tool_version": "0.1.0", "workload_id": "W02", "workload_name": "batch_grayscale",
            "dataset_id": "evbench-synth-v1", "dataset_images": 2, "dataset_manifest_sha256": "abc",
            "command": "python3 -m evbench run", "git_commit": "deadbeef", "dirty_worktree": False,
            "reproduce_command": "bash reproduce.sh", "params": {"workers": [1, 2], "repeats": 3, "warmup": 1, "sample_interval_s": 0.05},
        }
        scores = score.quality_score(env, config, {1: _agg(1, 100.0), 2: _agg(2, 180.0, ctx=10.0)}, {"a": True}, {"reproduce.sh": True}, "deadbeef")
        html = report.render_report({"environment": env, "config": config, "runs": [], "aggregates": {1: _agg(1, 100.0), 2: _agg(2, 180.0, ctx=10.0)}, "diagnosis": diag, "scores": scores})
        self.assertIn("EulerVisionBench 实验报告", html)
        if not env["os"]["is_openeuler"]:
            self.assertIn("不得作为 openEuler 平台上的性能实验数据引用", html)


if __name__ == "__main__":
    unittest.main()
