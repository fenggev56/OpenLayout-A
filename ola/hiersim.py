"""Which post-route simulation a hierarchical design has: the PLL bench (ola/pllsim.py, designs/<name>/testbench.json) or the ADC
benches of the evaluation set (ola/adcsim.py, eval_set/adc/<name>/reference/testbench/tb.json). Both modules have the same
functions (testbench, available, schematic_result, post_route, add_view, module_sim, rules, table), so the flow calls
`of(name).post_route(...)` and does not know which circuit it is.

Every result names its headline metric: "f_out_Hz" for a PLL (the output frequency at lock), "performance_index" for an ADC
(100 = the schematic; see adcsim). `key(result)` and `label(result)` read it from a post_route() or module_sim() result.
"""
from . import adcsim, pllsim


def of(name):
    return adcsim if adcsim.testbench({"name": name}) is not None else pllsim


def key(result):
    return (result or {}).get("headline") or "f_out_Hz"


def label(result):
    return (result or {}).get("headline_label") or "output frequency"
