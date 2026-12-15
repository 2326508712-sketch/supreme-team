# EVBench 设计文档 v0.1（初稿）

- 项目名称：面向 openEuler 的视觉计算负载性能评估与智能诊断工具（EulerVisionBench，简称 EVBench）
- 版本：v0.1（首版原型，2026-12-15）
- 团队：supreme-team（三名成员）
- 文档状态：初稿。**首版仅在 Windows Git Bash 完成功能冒烟，未在 openEuler 实机验证**；文中标注“拟实现/规划”的内容不属于已实现范围。

## 1. 背景与定位

通用性能工具（perf、sysbench、stress-ng 等）输出的是分散的硬件/内核指标，使用者仍需自行判断“当前业务为什么慢、慢在哪里、调什么参数”。本项目面向 openEuler，以批量图像处理这一真实视觉业务负载为基准，将内核可观测数据映射为业务性能表现，输出**有证据、有置信度、可复现**的瓶颈诊断与调优建议。

首版不追求支持所有操作系统，也不在未验证前宣称“openEuler 专有优化”；先把通用 Linux 接口上的采集—诊断—报告闭环跑通，再逐步叠加 openEuler 版本/内核配置/调度特性的适配规则。

## 2. 总体架构（三层）

| 层 | 组成 | v0.1 状态 |
|---|---|---|
| 第三层：应用与决策层 | 实验编排、性能评分、诊断报告、可视化、历史对比 | 已实现 CLI、HTML 报告、实验质量评分；图表/看板与历史对比为规划 |
| 第二层：性能建模与诊断层 | 指标标准化、多维映射、规则诊断、评分引擎 | 已实现规则版诊断（仅 D1/D4 判定）与 EQ-v0.1；六维加权 V-RBD 与 EVPS 标定为规划 |
| 第一层：openEuler 原生系统层 | 环境探测、内核数据采集、视觉负载、原始数据存储 | 已实现只读环境探测、`/proc/stat` 采样、`RUSAGE_CHILDREN`、W02 灰度负载；PMU/tracepoint/eBPF/NUMA 为规划 |

数据流：`probe → dataset → workload → collector → raw CSV/JSON → aggregate → diagnosis → quality score → report.html → checksums.sha256`。

## 3. 第一层：环境探测与数据采集

### 3.1 环境指纹（`evbench/env_probe.py`）

只读采集以下数据源，任一缺失记录在 `missing_sources`，不抛异常：

| 类别 | 数据源 | 输出字段 |
|---|---|---|
| 操作系统 | `/etc/os-release` | `os.id/name/version/pretty_name/is_openeuler` |
| 内核 | `uname`、`/proc/cmdline` | `kernel.release/version/machine/cmdline` |
| CPU | `/proc/cpuinfo`、`/sys/devices/system/cpu/cpu0/cache` | 逻辑核、物理核、型号、缓存层级 |
| 内存 | `/proc/meminfo` | MemTotal/MemAvailable/SwapTotal/SwapFree（MiB） |
| 资源控制 | `/sys/fs/cgroup/cgroup.controllers` | `cgroup_version`、`cgroup_controllers` |
| 性能计数器权限 | `/proc/sys/kernel/perf_event_paranoid` | 整数（仅探测，首版未使用 PMU） |
| 追踪能力 | `/sys/kernel/tracing` 或 `/sys/kernel/debug/tracing` | `tracefs` 路径或 null |
| 系统压力 | `/proc/pressure/{cpu,memory,io}` | 解析后的 some/full 指标字典或 null |
| 调频 | `/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor` | governor 名称或 null |

`os.is_openeuler` 仅依据 `/etc/os-release` 字符串判定，**不代表能力适配已完成**；报告在非 openEuler 环境会显示明确警告，禁止将其数据当作 openEuler 实验数据引用。

### 3.2 采集器（`evbench/collector.py`）

- **整机 CPU 采样**：后台线程按 `--sample-interval`（默认 50ms）读取 `/proc/stat` 首行，差分计算 `system_cpu_util = Δbusy/Δtotal`、`iowait_ratio`，并记录 1 分钟 loadavg。
- **进程级记账**：每次运行前后读取 `resource.getrusage(RUSAGE_CHILDREN)` 差分，得到子进程 user/sys CPU 时间、自愿/非自愿上下文切换、次要/主要缺页。仅 Linux 有效；在非 Linux 平台 `rusage_supported=false`，诊断不会基于缺失数据下结论。
- **失败降级**：数据源缺失时字段为 `null` 或空样本，报告中显示 N/A，不伪造为 0 测量值。

### 3.3 视觉负载 W02（`evbench/workload.py`）

- 首版实现 **W02 批量灰度转换**：P6 PPM 解码 → BT.601 整数加权灰度（`Y=(299R+587G+114B+500)//1000`）→ 输出校验和。
- 合成图像集 `evbench-synth-v1`：固定种子（默认 20261215）生成 24 张 480×360 渐变 + 噪声图像，写入 `datasets/synth_v1`（不入库，可确定性再生）。`manifest.json` 记录每张文件 SHA-256 与 `manifest_sha256`，作为数据集指纹写入实验配置。
- 并行方式：`multiprocessing`（显式 `spawn` 上下文），workers 可配；单次运行返回 `images/pixels/checksum`，同配置多次运行校验和必须一致，否则实验直接失败。
- 边界：合成集仅用于负载性能测试，不代表真实业务图像分布；W01/W03–W10 与真实巡检/仪表图像集为后续工作。

## 4. 第二层：诊断与评分

### 4.1 规则版诊断（`evbench/diagnose.py`，`evbench-rule-diagnosis-v0.1`）

按 D1–D6 六个维度输出结构化结果 `{status, confidence, evidence[], suggestion[]}`，`status ∈ {detected, not_detected, insufficient_data}`：

| 编号 | 维度 | v0.1 规则 | 置信度 |
|---|---|---|---|
| D1 | CPU 计算饱和 | 单 worker `cpu_util = 子进程CPU时间/墙钟 ≥ 85%` → detected | medium（若整机采样可用）/ low |
| D4 | 并行扩展与调度开销 | `扩展效率 = 吞吐(w)/(吞吐(1)×w) < 65%` → 扩展受限；同时 `每张图上下文切换次数放大 ≥ 1.3×` → medium，否则 low 并声明“不足以归因调度” | medium / low |
| D2 | 内存访问 | 仅记录次要缺页/张，**不判定** | insufficient_data |
| D3 | 缓存效率 | 未采集 PMU，**不判定** | insufficient_data |
| D5 | NUMA 局部性 | 未采集，**不判定** | insufficient_data |
| D6 | 系统资源竞争 | 仅记录整机利用率/loadavg，**不判定** | insufficient_data |

主要瓶颈选择：D4 detected 时优先报调度（同时若 D1 detected 记为次要候选）；否则 D1 detected 报 CPU 计算；都未触发则明确写“未触发规则，不代表无瓶颈”。阈值均为未标定的工程初值，置信度上限 medium。V-RBD 六维加权公式、证据交叉验证与置信度标定属于后续研究与实验内容，当前不以“V-RBD 已实现”表述。

### 4.2 实验质量评分 EQ-v0.1（`evbench/score.py`）

五个维度各 20%：环境信息完整性（9 项）、参数完整性（6 项）、多次运行稳定性（吞吐 CV 阈值 2%/5%/10%）、原始数据完整性、可复现性（复现脚本、数据集指纹、Git 提交、原始文件）。等级 A≥90 / B≥75 / C≥60 / D。

**性能总分 EVPS**：v0.1 状态为 `not_calibrated`，`value=null`。原因：六维权重需要基准平台与敏感性实验标定，没有标定数据时输出数字属于伪精确。后续将按“视觉计算吞吐 25% / 多核扩展 20% / 内存访问 15% / 缓存利用 15% / 调度效率 15% / 延迟稳定性 10%”的设计草案，在基准平台完成标定与覆盖率标注后启用。

## 5. 实验规范与可复现

- 每次实验输出独立目录（见 README §4），记录工具版本、Git commit、命令、数据集 fingerprint、环境指纹、原始 CSV、聚合 JSON、诊断 JSON、评分 JSON、报告、复现脚本与 `checksums.sha256`（LF 换行，Linux/Git Bash 可直接 `sha256sum -c`）。
- `reproduce.sh` 默认输出到 `experiments/REPRO-<原实验目录名>`，不覆盖原始实验。
- 工作区有未提交改动时 `dirty_worktree=true`，报告会提示应以记录的文件校验和与提交为准。
- 系统参数默认只读；首版不修改调度策略、亲和性或 cgroup 配置。

## 6. openEuler 专用性：当前状态与计划（诚实声明）

**当前已做**：探测 openEuler 标识、内核版本、启动参数、cgroup 版本、PSI、`perf_event_paranoid`、tracefs、cpufreq governor，为版本/能力适配提供原始依据。

**尚未做**：openEuler 版本兼容矩阵、内核配置差异识别、调度/资源管理专项实验、AArch64（鲲鹏）实机适配、国产硬件兼容性声明。

**下一步（Phase 1.1 起）**：在 openEuler 24.03 LTS（具体版本与镜像以官网为准）实机运行基线，记录内核配置与可用接口；对照社区版内核识别差异；将“专用适配规则”做成显式规则表并逐条实机验证后再写入文档与论文/PPT。不会仅凭系统名称宣称“深度适配”。

## 7. 风险与边界

| 风险 | 应对 |
|---|---|
| 纯 Python 负载与采集器开销占比高 | 首版先跑通；后续将采集/负载热点迁移至 C，单列采集开销评估实验 |
| 合成数据集不代表真实业务 | 后续加入真实巡检/仪表图像集并记录来源与许可 |
| 规则阈值未标定、样本量小 | 所有结论附证据与置信度，置信度上限 medium，实机标定后再提高 |
| 非 openEuler 环境误用数据 | 报告横幅警告 + README/文档多处声明；实机数据独立生成 |
| AI 使用合规 | 见 §8，四处披露 + 原始交互归档 + 人工审核 |

## 8. AI 使用声明（初稿，随进展更新）

| 记录 | 工具 / 模型 | 使用场景 | 人工贡献 | AI 贡献 | 状态 |
|---|---|---|---|---|---|
| AI-0001 | ChatGPT / GPT-6.2 | 项目定位、合规与初步路线 | 提供赛题与规则 | 定位与流程建议 | 待人工审核 |
| AI-0002 | ChatGPT / GPT-6.2 | AI 记录机制设计与文件生成 | 提出部署要求 | 台账、声明、Hook 与模板 | 待人工审核 |
| AI-0003 | WorkBuddy / DeepSeek-V4.1-Flash | 本地部署、Hook 测试、双仓推送 | 提出部署要求并授权 | 执行部署、测试与记录 | 已执行，待人工审核 |
| AI-0004 | ChatGPT / GPT-6.2 | 项目定位细化、三层架构、技术路线论证 | 提出 openEuler 专用、视觉负载、指标映射、评分与分工 | 架构、V-RBD/评分草案、阶段路线 | 待人工审核与实机验证 |
| AI-0005 | WorkBuddy / DeepSeek-V4.1-Flash | 首版原型设计与编码、文档初稿 | 提出首版目标并要求尽快提交 | v0.1 代码、测试、README 与本文档初稿 | 已通过 Windows 冒烟；待实机验证与人工审核 |

说明：上表为摘要，完整字段与原始对话归档要求见 `docs/ai_usage/AI_USAGE_LOG.md`、`docs/ai_usage/interactions/` 与 `docs/ai_usage/verification/TEMPLATE.md`；原始对话需由团队成员另行保存归档，本表不是逐字转录。AI 生成内容尚未经团队成员逐项审核，`Human-Review` 均为 `Pending`。

## 9. 团队分工（暂定）

| 模块 | 张安浩 | 成员二 | 成员三 |
|---|---|---|---|
| 总体架构、openEuler 适配、采集器、PMU/调度分析、指标映射、诊断算法、评分体系 | 主责 | 参与 | 参与 |
| 批量视觉负载与数据集 Demo | 指导 | 主责 | — |
| 可视化 / 报告 Demo | 指导 | — | 主责 |
| 测试案例、兼容性验证、文档与答辩 | 主责/参与 | 参与 | 参与 |

## 10. 版本记录

- v0.1（2026-12-15）：首版原型。环境探测、W02 合成负载、基础采集、规则诊断（D1/D4）、EQ-v0.1、HTML 报告、复现脚本、11 项单元测试；Windows 功能冒烟通过；openEuler 实机待验证。
