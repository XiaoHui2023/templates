"""Loaded only as a test fixture in an isolated template copy."""
from typing import Literal

from model.coefficient_search import Coefficient, CoefficientProblem
from node.synthesis import SynthesizedNode
from registers.program import group_reg_write_templates


class ProbeSynth(SynthesizedNode):
    kind: Literal["probe_synth"] = "probe_synth"
    plan_group = "pll"
    program_variant = "probe"
    function_prefix = "pll_mini_config_"
    configuration_key = "probe_config"
    frequency_rule = "probe_freq"
    ready_key = "status"
    output_names = ("a", "b")
    published_ports = output_names
    reg_keys = frozenset(("status", "gain", "left", "right"))

    def coefficient_problem(self, settings):
        return CoefficientProblem({
            "gain": Coefficient(1, 3, (("gain", 0),)),
            "left": Coefficient(0, 5, (("left", 0),)),
            "right": Coefficient(0, 5, (("right", 0),)),
        }, {
            "a": lambda ref, values: ref * values["gain"] + values["left"],
            "b": lambda ref, values: ref * values["gain"] + values["right"],
        }, legal=lambda values: values["left"] + values["right"] <= 5)

    def slot_specs(self, index):
        return (("probe_cfg", self.configuration_keys(None)),)

    def configuration_keys(self, configurations):
        return ("gain", "left", "right")

    def write_templates(self, index):
        return group_reg_write_templates(index, self, self.configuration_keys(None),
                                         slot_id="probe_cfg",
                                         value_expr_for_key=str, comment_for_key=str)
