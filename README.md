# EulerVisionBench（EVBench）

面向 openEuler 的视觉计算负载性能评估与智能诊断工具 —— 操作系统应用开发华东区域赛参赛作品（supreme-team）。

> **当前状态：v0.1 首版原型（MVP）**
> 已在 Windows Git Bash 完成功能冒烟与流程验证；**尚未在 openEuler 实机上运行**，仓库中不包含任何 openEuler 性能实验数据。请勿把非 openEuler 环境的运行结果当作参赛实验数据引用。

## 1. 项目定位

不追求跨操作系统兼容，聚焦 openEuler 专用适配：以**批量图像处理**作为具有实际应用价值的基准负载，把内核可观测事件映射到视觉任务性能，自动给出瓶颈定位、证据与参数调优建议，并保证实验可复现、可追溯。

目标用户不需要自己拼装 perf / sysstat / stress-ng，而是运行一条命令得到：环境指纹 → 指标 → 诊断结论 → 证据 → 建议 → 可复现实验记录。

## 2. v0.1 已实现范围

| 层 | v0.1 已实现 | 说明 |
|---|---|---|
| 应用与决策层 | 单命令实验编排、自包含 HTML 报告、实验目录与校验和、复现脚本 | `python3 -m evbench run` |
| 性能建模与诊断层 | 规则版诊断原型（D1–D6 六维度输出，仅 D1/D4 有判定规则）、实验质量评分（EQ-v0.1） | 未采集维度一律标记 `insufficient_data`；EVPS 性能总分未标定，不输出伪精确数值 |
| openEuler 原生系统层 | 只读环境探测（OS/内核/CPU/内存/cgroup/PSI/perf_event_paranoid/tracefs/cpufreq）、`/proc/stat` 采样、`RUSAGE_CHILDREN` 资源统计、W02 批量灰度负载 | 目前使用 Linux 通用接口，openEuler 专属适配规则尚未实现 |

**明确未实现（写在路线图里，不在首版中声称）**：PMU / `perf_event_open()`、eBPF、tracepoints、NUMA、内存带宽、W01/W03–W10 其余负载、六维加权 V-RBD 公式与置信度标定、EVPS 真实权重标定、参数自动优化、AArch64 适配、RPM 打包、Web 实时看板。

## 3. 快速开始（openEuler / Linux）

依赖：Python 3.8+，首版只用标准库，无需 pip 安装。

```bash
# 0) 环境要求：Linux（目标 openEuler）；Windows 仅建议用于开发自测
python3 --version

# 1) 查看环境指纹（只读，不修改系统）
python3 -m evbench probe
python3 -m evbench probe --out env.json

# 2) 运行完整实验（首次会自动生成确定性的合成图像集 datasets/synth_v1）
python3 -m evbench run \
  --dataset datasets/synth_v1 \
  --workers 1,2,4 \
  --repeats 3 \
  --warmup 1 \
  --out experiments/EXP-000001

# 3) 查看报告（任选其一）
ls experiments/EXP-000001
# 用浏览器打开 experiments/EXP-000001/report.html；实机上可用 python3 -m http.server 后访问

# 4) 校验实验文件并复现
cd experiments/EXP-000001 && sha256sum -c checksums.sha256 && cd ..
bash experiments/EXP-000001/reproduce.sh   # 默认输出到 experiments/REPRO-EXP-000001

# 5) 运行单元测试（11 项）
python3 -m unittest discover -s tests -v
```

Git Bash 中 `python3` 不存在时改用它提供的 `python`。

## 4. 实验产物

```
experiments/EXP-000001/
├── environment.json         # 环境指纹（含缺失数据源清单）
├── dataset_manifest.json    # 数据集清单与 manifest_sha256
├── workload_config.json     # 负载/参数/命令/Git 提交/复现命令
├── raw/
│   ├── runs.csv             # 每次运行原始指标
│   └── system_samples.csv   # /proc/stat 采样序列
├── processed/
│   ├── metrics.json         # 各 worker 配置聚合指标
│   ├── diagnosis.json       # 诊断发现、证据、置信度、覆盖维度
│   └── scores.json          # 实验质量评分 + EVPS 占位说明
├── figures/                 # 预留（v0.1 暂未生成图表）
├── report.html              # 自包含实验报告
├── reproduce.sh             # 复现脚本
└── checksums.sha256         # 全部产物的 SHA-256
```

对目录清单的说明：完整蓝图中的 `hardware.json / kernel_config.json / scheduler_state.json / service_state.json` 在 v0.1 中合并进 `environment.json`，后续版本按规范拆分。

## 5. 诊断规则（首版）

- **D1 CPU 计算饱和**：单 worker 进程 CPU 时间 ÷ 墙钟 ≥ 85% → `detected`；需要可用的 `RUSAGE_CHILDREN` 记账。
- **D4 并行扩展与调度开销**：某 workers 配置的并行扩展效率 = 吞吐(w) ÷ (吞吐(1) × w) < 65% → 扩展受限；若同时每张图上下文切换次数较单 worker 放大 ≥ 1.3 倍 → 置信度 medium，否则 low（不足以归因调度）。
- **D2 内存访问 / D3 缓存效率 / D5 NUMA / D6 系统资源竞争**：v0.1 **不判定**，输出 `insufficient_data` 并写明缺少什么数据。
- 阈值是工程经验初值，**未标定**，所有置信度最高为 medium。报告中每条结论都附带证据与建议，原始数据可核对。

## 6. 目录结构

```
evbench/            首版原型源码
  env_probe.py      只读环境探测
  workload.py       W02 批量灰度负载 + 可复现合成数据集
  collector.py      /proc/stat 采样 + RUSAGE_CHILDREN
  diagnose.py       规则版诊断（V-RBD 的 v0.1 最小实现）
  score.py          EQ-v0.1 实验质量评分 + EVPS 占位
  report.py         自包含 HTML 报告
  runner.py         实验编排、校验和、复现脚本
  __main__.py       CLI
tests/              单元测试（标准库 unittest）
docs/design/        设计文档（v0.1 初稿）
docs/ai_usage/      AI 使用声明、台账、交互记录与验证模板
experiments/        实机实验产出（当前仓库尚无 openEuler 实机实验）
```

## 7. 下一阶段（到 12/24 的优先顺序）

1. 在 openEuler 实机（虚拟机）上完成基线实验，产出 `experiments/EXP-000001` 真实数据与截图；
2. 采集 PMU（`perf_event_open`）与可选 tracepoint，补充 D3 缓存、D4 调度证据；
3. 扩展视觉负载（W01、W03）与真实巡检/仪表图像集，校验合成集与真实集差异；
4. V-RBD 六维加权与阈值标定、EVPS 基准标定（需对照实验数据支撑）；
5. Web 看板 / Demo 集成、RPM 打包、openEuler 24.03 LTS 版本与能力矩阵调研。

## 9. AI 使用与合规

本项目使用 AI 工具辅助设计与编码。AI 交互记录见 `docs/ai_usage/`，当前已登记 AI-0001 至 AI-0005。AI 生成内容均须经团队成员人工审核、在 openEuler 实机验证后才可写入正式成果；未验证内容已在本 README 与报告中明确标注。

## 10. 团队分工（暂定）

| 成员 | 主要职责 |
|---|---|
| 张安浩 | 总体架构、环境探测与内核数据采集、规则诊断、性能评分、集成与文档统稿 |
| 成员二 | 视觉负载与数据集 Demo、测试案例设计、兼容性验证参与 |
| 成员三 | 可视化/报告 Demo、文档与答辩 PPT 协助、测试反馈 |
