# Skill packs

A skill is layout know-how in plain text that the worker and the reviewer read with the task. Rules (`principles/`) say what is
checked; skills say how to get there. Skills are grouped in packs:

| Folder | Read for | Written by |
|---|---|---|
| `general/` | every design | people |
| `pll/`, `amp/`, `adc/`, `ldo/` | designs of that circuit type (`packs.json` decides) | people |
| `learned/` | the same designs as the pack of the same name | `scripts/distill_parasitics.py` (pll) and `scripts/distill_lessons.py` (the other packs), from finished runs and debugger lessons; do not edit by hand |

## How a file is used

- A file is Markdown. The text before the first `## ` heading is its introduction; each `## <stage>` section belongs to one stage:
  `floorplan`, `placement`, `routing` (one block or cell), `top_floorplan`, `top_routing` (the top level of a hierarchical design),
  `debug` (the debugger agent, which looks for the cause of performance lost after layout).
  An agent in stage S gets the introduction and the section `## S` of every file that applies. A file without a section for the
  stage is not loaded for it, so a file costs prompt length only where it has something to say.
- A file may start with `<!-- applies to: word, word, ... -->`. Then it is read only for designs whose category, name, title or
  block name contains one of these words (for example `vco` for the oscillator block of a PLL; a word of fewer than four letters must
  begin a name: `div` fits `div3`). Without that line it is read for
  the whole pack.
- `ola/prompts.py` (`skills`, `packs_for`) does the loading; `tests/debugger_test.py` checks which files a design gets.

## Adding expertise

1. Pick the pack (or make a folder and add it to `packs.json` with the words that identify its designs).
2. Add a file, or a bullet to an existing section. Write what to do and why, with a number where there is one ("under 5 fF of wire
   on a ring node", not "keep it short"). Name tools and rule ids the agent can act on (`get_parasitics`, RT-18).
3. Keep it short: every line is read in every round of that stage.

## Self-improvement

- `scripts/distill_parasitics.py` reads the finished runs (extracted netlists, module and whole-design simulations, debugger
  tickets and what their fixes gained) and writes `learned/<pack>.md` (what counts as a large parasitic for this kind of circuit,
  measured) and `knowledge/parasitics.json` (the numbers, with suggested rule limits). `--apply` copies the suggested limits into
  `principles/rules.json`.
- `learned/lessons.jsonl` is the log the debugger appends to: one line per ticket with its cause, the fix that was tried and the
  measured result. The distill script turns the lessons that repeat into text.
