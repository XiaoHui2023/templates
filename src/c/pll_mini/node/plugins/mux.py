from __future__ import annotations

from typing import Dict, Literal, Optional

from diagnostics import field_error
from model.freq_graph import Port, parse_port_ref
from model.smt import act as _act
from model.smt import freq as _freq
from pydantic import (
    Field,
    PrivateAttr,
    ValidationInfo,
    computed_field,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError
from reg_paths import validate_optional_reg

from node.base import NodeBase, _validation_node_name


def _input_number(value: object) -> int:
    """Read an input number without rounding or converting a boolean."""
    if type(value) is int or isinstance(value, str):
        try:
            number = int(value)
        except ValueError:
            pass
        else:
            if number >= 0:
                return number
    raise PydanticCustomError(
        "mux_input_number", "输入编号 {value} 应为非负整数", {"value": repr(value)},
    )


class MuxNode(NodeBase):
    constraint_fields = {
        "sel": ("sel", "source"),
        "configured_sel": ("sel", "source"),
        "init_sel": ("init_sel", "source"),
        "arm_": ("source", "sel"),
    }
    plan_priority = 30
    _input_config_keys: dict[str, str | int | None] = PrivateAttr(default_factory=dict)

    @classmethod
    def terminal_demand_from_config(cls, value, *, frequency: bool) -> bool:
        init = value.get("init_sel") if isinstance(value, dict) else value.init_sel
        return frequency or init is not None

    @field_validator("source", mode="before")
    @classmethod
    def _normalize_inputs(cls, value, info: ValidationInfo):
        """将输入编号统一为非负整数字符串，并拒绝重复编号。"""
        if isinstance(info.context, dict):
            info.context.pop("mux_input_keys", None)
        if not isinstance(value, dict):
            return value
        result = {}
        for key, raw in value.items():
            normalized = str(_input_number(key))
            if normalized in result:
                raise PydanticCustomError(
                    "duplicate_mux_input", "输入编号 {value} 与 {normalized} 重复",
                    {"value": repr(key), "normalized": repr(normalized)},
                )
            result[normalized] = raw
            if normalized != key and isinstance(info.context, dict):
                original = key if isinstance(key, (int, str)) else None
                info.context.setdefault("mux_input_keys", {})[normalized] = original
        return result

    @field_validator("sel", "init_sel", mode="before")
    @classmethod
    def _validate_selection(cls, value: object) -> int | None:
        return None if value is None else _input_number(value)

    def input_config_key(self, key: str) -> str | int | None:
        return self._input_config_keys.get(key, key)

    def add_constraints(self, builder) -> None:
        """仅选中输入参与输出频率传播。"""
        add_node_constraints(builder, self.name, self)

    def selected_input(self, model=None) -> str | None:
        """优先使用固定选择，其次读取求解结果。"""
        selected = (
            self.sel
            if self.sel is not None
            else (model.values(self.name).get("sel") if model else None)
        )
        return self.source.get(str(selected)) if selected is not None else None

    def frequency_parent(self, group: str = "") -> str | None:
        """仅固定选择或单输入时传播等频要求。"""
        selected = self.sel if self.sel is not None else self.init_sel
        if selected is not None:
            return self.source.get(str(selected))
        return next(iter(self.source.values())) if len(self.source) == 1 else None

    def input_condition(self, builder, key: str) -> str:
        """返回该输入被选中的 SMT 条件。"""
        return f"(= {builder.variable(self.name, 'sel')} {int(key)})"

    def read_solution(self, builder, raw, model) -> None:
        """读取输入选择变量。"""
        symbol = builder.variable(self.name, "sel")
        model.values(self.name)["sel"] = (
            raw[symbol] if self.reg else raw.get(symbol, self.sel or 0)
        )

    def control_encodings(self, builder) -> dict[str, tuple[str, str]]:
        """共享选择字段直接使用选择编号编码。"""
        return (
            {"reg": (self.reg, builder.variable(self.name, "sel"))} if self.reg else {}
        )

    def resolved_values(self, model) -> dict[str, object]:
        """读取合法输入编号，不修改写寄存器节点的求解值。"""
        selected = (
            self.sel if self.sel is not None else model.values(self.name).get("sel")
        )
        if str(selected) not in self.source:
            if self.reg:
                raise ValueError(
                    f"nodes[{self.name!r}].sel={selected!r} 不在合法输入编号 {sorted(self.source)}"
                )
            selected = min(map(int, self.source)) if self.source else 0
        return {"mux_sel": selected}

    def control_domain(self, builder, role: str, encoding: str, maximum: int) -> str:
        """只保留字段位宽可以表示的输入编号。"""
        legal = [int(key) for key in self.source if int(key) <= maximum]
        if len(legal) == len(self.source):
            return "true"
        choices = " ".join(f"(= {encoding} {key})" for key in legal)
        return f"(or {choices})" if choices else "false"

    def plan_patches(self, index, settings, resolved) -> list:
        """生成选择字段。"""
        from registers.plan import _patch

        return (
            [
                _patch(
                    index,
                    node_name=self.name,
                    raw_path=self.reg,
                    value=resolved.mux_sel,
                    note=f"{self.name} mux sel={resolved.mux_sel}",
                )
            ]
            if self.reg
            else []
        )

    kind: Literal["mux"] = "mux"
    source: Dict[str, str] = Field(
        default_factory=dict,
        description="多路输入：键为输入标签，值为前级引用。",
    )
    sel: Optional[int] = Field(
        None,
        ge=0,
        description="mux 选择值；省略表示由求解器决定；已填写时功能固定，不写 reg。",
    )
    reg: str = Field(
        "",
        description="mux 选择寄存器模型点分路径；多输入且未指定 sel 时必填。",
    )
    init_sel: Optional[int] = Field(
        None, ge=0, description="必须编程的输入编号；须配置 reg，不与固定 sel 共用。"
    )

    @computed_field(  # type: ignore[prop-decorator]
        description="mux 的 source 键最大值；YAML 不可传入。",
    )
    @property
    def mux_max_sel(self) -> int:
        if not self.source:
            return 0
        return max(int(k) for k in self.source.keys())

    @model_validator(mode="after")
    def _validate_mux(self, info: ValidationInfo) -> MuxNode:
        if isinstance(info.context, dict) and "mux_input_keys" in info.context:
            self._input_config_keys = info.context["mux_input_keys"]
        if self.init_sel is not None:
            name = _validation_node_name(self, info)
            if not self.reg or self.sel is not None:
                raise ValueError(f"nodes[{name!r}].init_sel requires reg and no fixed sel")
            if str(self.init_sel) not in self.source:
                raise ValueError(f"nodes[{name!r}].init_sel={self.init_sel} not in source")
        validate_optional_reg(
            self.reg, node_name=_validation_node_name(self, info), kind="mux"
        )
        if len(self.source) > 1 and self.sel is None and not self.reg:
            raise field_error(
                ("source",), "register_binding", "多输入 mux 须指定 reg 或固定 sel", self.source,
            )
        if self.reg and not self.source:
            raise ValueError(
                f"mux 节点 {_validation_node_name(self, info)!r} 写 reg 时 source 不能为空"
            )
        if self.sel is not None:
            if self.reg:
                raise ValueError(
                    f"mux 节点 {_validation_node_name(self, info)!r} "
                    f"已指定 sel 时 reg 应为空"
                )
            if str(self.sel) not in self.source:
                raise ValueError(
                    f"mux 节点 {_validation_node_name(self, info)!r} "
                    f"sel 为 {self.sel}，source 中没有该输入编号；可用编号 {sorted(self.source)}"
                )
        return self


def add_node_constraints(builder, name: str, node) -> None:
    act = _act(name)
    sel = builder.variable(name, "sel")
    builder._declare(sel, "Int")
    source_by_sel = {int(key): value for key, value in node.source.items()}
    keys = sorted(source_by_sel)
    if keys:
        choices = " ".join(f"(= {sel} {key})" for key in keys)
        builder._add(f"{name}__configured_sel_domain", f"(or {choices})")
    if not keys:
        builder._add(f"{name}__no_source_inactive", f"(not {act})")
        return
    if node.sel is not None:
        builder._add(f"{name}__sel_fixed", f"(= {sel} {node.sel})")
    if node.init_sel is not None:
        builder._add(f"{name}__init_sel", f"(= {sel} {node.init_sel})")
    for key in keys:
        parent = parse_port_ref(source_by_sel[key], ctx=f"{name}.source[{key}]")
        when = f"(and {act} (= {sel} {key}))"
        builder._add(
            f"{name}__arm_{key}__parent_active", f"(=> {when} {_act(parent.node)})"
        )
        builder._add(
            f"{name}__arm_{key}__freq",
            f"(=> {when} (= {_freq(Port(name, ''))} {_freq(parent)}))",
        )
