# OpenLayout-A

**状态：进行中的研究项目。** 代码、接口和结果都还在持续变化。调用
deepseek v4.1 flash api部署，效果比Claude Code(Opus5.5 high)效果还好。
[English](README.md)

OpenLayout-A 是一个由多个 LLM 智能体协作完成模拟 / 混合信号芯片版图的系统：在开源工艺 SKY130A 上，从 SPICE 网表出发，
生成通过 DRC、LVS 和版图后仿真检查的 GDS。全部使用开源工具：Magic、netgen、KLayout、ngspice，数字子模块使用
Yosys + OpenROAD。

![演示：智能体完成一个 350 MHz PLL 的版图，从单个模块到整个设计的签核](demo/pll_shi2007_demo.webp)

*演示会自动播放（约 1.5 分钟，循环）。同样内容的视频文件：[`demo/pll_shi2007_demo.mp4`](demo/pll_shi2007_demo.mp4)。*

## 工作方式

每个阶段都是同一个循环：

1. **Worker（执行者）**：一个调用版图工具的 LLM（创建器件组、布局、布线、测量）。
2. **规则关卡**：不经过模型，由工具在真实版图上测量各项规则（DRC、LVS、匹配、线长等）。
3. **Reviewer（审查者）**：第二个 LLM，阅读版图和测量结果；如果不通过，问题会退回给执行者。

单个单元依次经过：分析、布图规划、布局、布线、签核。大的设计先被切分成模块，每个模块由一组智能体负责，各组并行工作；
然后对完成的模块做顶层布图规划、顶层布线、检查和仿真：

```
网表 -> 架构划分 -> 模块（并行） -> 顶层布图规划 -> 顶层布线 -> 签核 -> 布线后仿真
```

运行过程中会实时打印当前阶段、每一轮审查的结论以及各项检查的结果。

## 演示

页面顶部的动画展示了一个 350 MHz PLL 的版图过程：一个模块的逐步完成、综合得到的分频器、全部模块、顶层布图规划、
顶层布线和签核。其中的每张图和每个数字都来自这次运行本身。视频文件
[`demo/pll_shi2007_demo.mp4`](demo/pll_shi2007_demo.mp4) 内容相同、过渡更平滑；请下载后播放（浏览器无法直接播放这种格式）。

完成的版图：

![示例 PLL 的完成版图](demo/signoff.png)

这次运行达到的结果：DRC 为 0（Magic 和 KLayout）、LVS 匹配，并且提取后的版图在闭环仿真中锁定在 350 MHz。
没有达到的：在固定控制电压下，提取后的振荡器比原理图慢 22% 到 27%，超出了流程自身 20% 的限制。

## 仓库内容

| 路径 | 内容 |
|---|---|
| `ola/` | 引擎：版图生成器、布线器、规则检查、智能体循环、仿真 |
| `run.py`、`run_pll.py` | 启动单元 / 层次化设计的运行 |
| `skills/`、`principles/` | 提供给智能体的版图经验和规则 |
| `designs/` | 三个示例设计（见下） |
| `scripts/`、`tests/` | 评测与报告脚本、测试 |
| `serve/` | 本地模型服务（vLLM）的启动脚本 |
| `docs/DEVELOPMENT_LOG.md` | 项目的详细开发日志（英文） |
| `demo/` | 演示视频和图片 |

示例设计（即智能体得到的文件：网表、约束、结构图）：

- `designs/opamp_miller`：两级 Miller 运放（单个单元）
- `designs/pll_shi2007`：350 MHz 电荷泵 PLL（层次化设计）
- `designs/adc_prefasi2009`：连续时间 delta-sigma ADC（层次化设计）

未包含：评测集及其测试平台和参考数据，以及以往运行的结果。因此部分版图后仿真无法仅凭本仓库运行。

## 环境要求

- Linux，Python 3.12
- SKY130A PDK、Magic、netgen、KLayout、ngspice（综合模块还需要 Yosys 和 OpenROAD）
- 一个支持工具调用、提供 OpenAI 兼容接口的模型：本地 vLLM 服务（项目默认使用 Qwen3.5-9B）或托管 API

## 快速开始

```bash
# 1. 在 env.sh 中设置 PDK、工具和 Python 的路径（其中的路径是占位符），然后
source env.sh

# 2a. 本地模型
serve/start_vllm.sh 0 8111 &

# 2b. 或者使用托管 API：把密钥放在环境变量中，不要写进本仓库的任何文件
export OLA_API_KEY=...            # 或写在 ~/.config/openlayout-a/openai.key 的第一行（chmod 600）

# 3. 运行一个单元
$OLA_PY run.py opamp_miller

# 4. 运行一个层次化设计
$OLA_PY run_pll.py pll_shi2007
```

每次运行的全部内容都写在 `runs/<设计名>/<时间戳>/` 下：版图（GDS）、检查报告、每一条提示词、工具调用和审查记录，以及一份报告。

## 说明

- 本仓库不保存任何 API 密钥。代码从 `$OLA_API_KEY` 或项目目录之外的文件读取密钥。
- 原先包含用户名的路径已替换为 `/home/USER` 和 `/data/USER`。
- 许可证：MIT，见 `LICENSE`。
