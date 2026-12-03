# OpenLayout-A

**Status: ongoing research project.** The code, the interfaces and the results change from week to week.

[中文说明](README_zh.md)

OpenLayout-A is a system in which a team of LLM agents draws analog and mixed-signal IC layouts on the open-source SKY130A
process, from a SPICE netlist to a GDS file that is checked by DRC, LVS and post-layout simulation. It uses open tools only:
Magic, netgen, KLayout, ngspice, and Yosys + OpenROAD for digital sub-blocks.

![Demo: the agents lay out a 350 MHz PLL, from one block to the sign-off of the whole design](demo/pll_shi2007_demo.webp)

*The demo plays by itself (1.5 minutes, then it starts again). The same as a video file: [`demo/pll_shi2007_demo.mp4`](demo/pll_shi2007_demo.mp4).*

## How it works

Every stage is the same loop:

1. **Worker**: an LLM that calls layout tools (create components, place, route, measure).
2. **Rule gate**: rules measured on the real layout by tools, without a model (DRC, LVS, matching, wire length, ...).
3. **Reviewer**: a second LLM that reads the layout and the measurements. If it fails the round, the issues go back to the worker.

A single cell goes through analysis, floorplan, placement, routing and sign-off. A large design is first cut into blocks; each
block gets its own agent team and the teams work in parallel; then the finished blocks are arranged, routed at the top level,
checked and simulated:

```
netlist -> architecture -> blocks (in parallel) -> top floorplan -> top routing -> sign-off -> post-route simulation
```

While a run goes on it prints its stages, the verdict of each review round and the results of the checks.

## Demo

The animation at the top of this page shows the work on a 350 MHz PLL: one block step by step, the synthesized divider, all
blocks, the top floorplan, the top routing and the sign-off. Every picture and number in it comes from the run itself. The
video file [`demo/pll_shi2007_demo.mp4`](demo/pll_shi2007_demo.mp4) has the same content with smooth transitions; download it
to play it (a browser does not play this file format).

The finished layout:

![The finished layout of the example PLL](demo/signoff.png)

What that run reached: DRC 0 (Magic and KLayout), LVS match, and the PLL locks at 350 MHz in a closed-loop simulation of the
extracted layout. What it did not reach: at a fixed control voltage the extracted oscillator is 22 to 27 % slower than the
schematic, which is outside the flow's own 20 % limit.

## What is in this repository

| Path | Content |
|---|---|
| `ola/` | the engine: layout generators, router, rule checks, agent loops, simulation |
| `run.py`, `run_pll.py` | start a run of a cell / of a hierarchical design |
| `skills/`, `principles/` | layout know-how and rules given to the agents |
| `designs/` | three example designs (see below) |
| `scripts/`, `tests/` | evaluation and report scripts, tests |
| `serve/` | start script for a local model server (vLLM) |
| `docs/DEVELOPMENT_LOG.md` | the long development log of the project |
| `demo/` | the demo video and pictures |

Example designs (the files the agents get: netlist, constraints, pictures):

- `designs/opamp_miller`: a two-stage Miller op-amp (a single cell)
- `designs/pll_shi2007`: a 350 MHz charge-pump PLL (hierarchical)
- `designs/adc_prefasi2009`: a continuous-time delta-sigma ADC (hierarchical)

Not included: the evaluation set with its testbenches and reference data, and the results of earlier runs. Some post-layout
simulations therefore cannot run from this repository alone.

## Requirements

- Linux, Python 3.12
- The SKY130A PDK, Magic, netgen, KLayout, ngspice (Yosys and OpenROAD for synthesized blocks)
- A model with tool calling behind an OpenAI-compatible API: a local vLLM server (the project default is Qwen3.5-9B) or a
  hosted API

## Quick start

```bash
# 1. set the paths of your PDK, tools and Python in env.sh (the paths in it are placeholders), then
source env.sh

# 2a. a local model
serve/start_vllm.sh 0 8111 &

# 2b. or a hosted API: put the key in the environment, never in a file of this repository
export OLA_API_KEY=...            # or one line in ~/.config/openlayout-a/openai.key (chmod 600)

# 3. a cell
$OLA_PY run.py opamp_miller

# 4. a hierarchical design
$OLA_PY run_pll.py pll_shi2007
```

A run writes everything to `runs/<design>/<time stamp>/`: the layout (GDS), the check reports, every prompt, tool call and
review, and a report.

## Notes

- No API key is stored in this repository. The code reads a key from `$OLA_API_KEY` or from a file outside the project folder.
- Paths that contained a user name were replaced by `/home/USER` and `/data/USER`.
- Licence: MIT, see `LICENSE`.
