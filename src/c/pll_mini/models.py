from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any, List

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationInfo,
    computed_field,
    field_serializer,
    field_validator,
    model_validator,
)

_C_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

from model.nodes import ExtraRegEntry, Tree
from registers.plan import (
    ConfigPlan,
    HeaderAddressPlan,
    build_config_plan,
    build_header_address_plan,
    collect_used_regs,
)
from load.ralf_load import load_regmodel_from_ralf
from load.regmodel import Reg, RegModelIndex
from registers.resolve import TreeResolve, resolve_tree
from load.tools import log_stage_done, log_stage_start

_ModelCacheKey = tuple[str, str, tuple[str, ...]]
_CACHE_LOCK = threading.RLock()
_TREE_RESOLVE_CACHE: dict[_ModelCacheKey, TreeResolve] = {}
_TREE_RESOLVE_ERROR_CACHE: dict[_ModelCacheKey, str] = {}
_CONFIG_PLAN_CACHE: dict[_ModelCacheKey, ConfigPlan] = {}
_HEADER_REGS_CACHE: dict[_ModelCacheKey, List[Reg]] = {}
_HEADER_ADDRESS_PLAN_CACHE: dict[_ModelCacheKey, HeaderAddressPlan] = {}


class PluginOutputSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")
    outputs: list[str]


class Settings(BaseModel):
    model_config = ConfigDict(extra="allow")

    @model_validator(mode="after")
    def _parse_plugin_settings(self):
        from node.registry import parse_plugin_settings

        object.__setattr__(
            self,
            "__pydantic_extra__",
            parse_plugin_settings(self.__pydantic_extra__ or {}),
        )
        return self

    main_fn: str = Field(
        "pll_mini_config",
        min_length=1,
        description="生成 C 源文件中配置入口函数名。",
    )
    header_guard: str = Field(
        "PLL_MINI_H",
        min_length=1,
        description="头文件 include guard 宏名。",
    )
    source_guard: str = Field(
        "PLL_MINI_C",
        min_length=1,
        description="源文件 include guard 宏名，避免被多次 include。",
    )
    solve_timeout_ms: int | None = Field(
        None,
        ge=1,
        description="定向搜索求解超时，毫秒；省略则不限时。",
    )
    lock_poll_attempts: int = Field(
        10_000, ge=1, le=2_147_483_647, description="每个 PLL 的最大锁定位读取次数。"
    )
    debug_consolver_smt_path: str | None = Field(
        None,
        description="调试用 SMT-LIB 输出路径；相对路径按输入 YAML 所在目录解析。",
    )
    period_tolerance: float = Field(
        0.01,
        ge=0,
        le=1,
        description="分频求解允许的相对频率偏差。",
    )
    reg_base_offset: int = Field(
        0,
        ge=0,
        description="寄存器整体偏移地址。",
    )
    plugin: dict[str, PluginOutputSettings] = Field(default_factory=dict)

    @field_validator("plugin", mode="before")
    @classmethod
    def _collect_output_settings(cls, value):
        from node.registry import OUTPUT_SETTING_SCOPES

        if not isinstance(value, dict):
            return value
        return {scope: options for scope, options in value.items()
                if scope in OUTPUT_SETTING_SCOPES
                and (not isinstance(options, dict) or "outputs" in options)}

    @model_validator(mode="after")
    def _validate_identifiers(self) -> Settings:
        for name, value in (
            ("main_fn", self.main_fn),
            ("header_guard", self.header_guard),
            ("source_guard", self.source_guard),
        ):
            if not _C_IDENT.match(value):
                raise ValueError(f"{name} {value!r} 须为合法 C 标识符")
        return self


class Models(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ralf: str = Field(..., min_length=1, description="RALF 文件路径。")
    ralf_include_dirs: List[str] = Field(
        default_factory=list,
        description="RALF 引用其它文件时的额外搜索目录。",
    )
    nodes: dict[str, Any] = Field(
        ...,
        min_length=1,
        description="时钟节点表，键即节点名；节点体内不写 name。",
    )
    extra_regs: List[ExtraRegEntry] = Field(
        default_factory=list,
        description="PLL 锁定等待之后、普通器件 steps 之前写入的寄存器 field 列表。",
    )
    settings: Settings = Field(
        default_factory=Settings,
        description="全局选项。",
    )

    _regmodel: List[Reg] = PrivateAttr(default_factory=list)
    _reg_index: RegModelIndex | None = PrivateAttr(default=None)
    _tree: Tree | None = PrivateAttr(default=None)
    _tree_resolve: TreeResolve | None = PrivateAttr(default=None)
    _config_plan: ConfigPlan | None = PrivateAttr(default=None)
    _header_regs: List[Reg] | None = PrivateAttr(default=None)
    _header_address_plan: HeaderAddressPlan | None = PrivateAttr(default=None)
    _yaml_dir: Path | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _build_tree(self) -> Models:
        tree = self._parse_tree()
        object.__setattr__(
            self,
            "_tree",
            tree,
        )
        object.__setattr__(self, "nodes", tree.nodes)
        return self

    def _parse_tree(self) -> Tree:
        return Tree.model_validate(
            {"nodes": self.nodes, "extra_regs": self.extra_regs},
            context={"output_names": {name: config.outputs for name, config in self.settings.plugin.items()}},
        )

    @property
    def tree(self) -> Tree:
        if self._tree is None:
            object.__setattr__(
                self,
                "_tree",
                self._parse_tree(),
            )
        return self._tree

    @model_validator(mode="after")
    def _load_regmodel(self, info: ValidationInfo) -> Models:
        yaml_dir: Path | None = None
        ctx = info.context or {}
        raw_dir = ctx.get("yaml_dir")
        if isinstance(raw_dir, (str, Path)):
            yaml_dir = Path(raw_dir)
        object.__setattr__(self, "_yaml_dir", yaml_dir)
        started_at = log_stage_start(
            "models",
            "load",
            "regmodel",
            ralf=self.ralf,
            include_dirs=len(self.ralf_include_dirs),
        )
        regs = load_regmodel_from_ralf(
            self.ralf,
            yaml_dir=yaml_dir,
            include_dirs=self.ralf_include_dirs,
            base_offset=0,
        )
        log_stage_done("models", "load", "regmodel", started_at, regs=len(regs))
        object.__setattr__(self, "_regmodel", regs)
        object.__setattr__(self, "_reg_index", RegModelIndex(regs))
        return self

    @property
    def regmodel(self) -> List[Reg]:
        return list(self._regmodel)

    def _cache_key(self) -> _ModelCacheKey:
        return (
            self.tree.model_dump_json(exclude={"nodes_ordered", "children_by_node"}),
            self.settings.model_dump_json(),
            tuple(reg.model_dump_json() for reg in self._regmodel),
        )

    @property
    def tree_resolve(self) -> TreeResolve:
        with _CACHE_LOCK:
            if self._tree_resolve is not None:
                return self._tree_resolve
            key = self._cache_key()
            cached = _TREE_RESOLVE_CACHE.get(key)
            if cached is not None:
                self._tree_resolve = cached
                return cached
            cached_error = _TREE_RESOLVE_ERROR_CACHE.get(key)
            if cached_error is not None:
                raise RuntimeError(cached_error)
            s = self.settings
            started_at = log_stage_start(
                "models",
                "compute",
                "tree_resolve",
                nodes=len(self.tree.nodes),
            )
            try:
                result = resolve_tree(
                    self.tree,
                    solve_timeout_ms=s.solve_timeout_ms,
                    period_tolerance=s.period_tolerance,
                    plugin_settings=s,
                    debug_consolver_smt_path=self._resolve_debug_path(
                        s.debug_consolver_smt_path
                    ),
                    reg_index=self._reg_index,
                )
            except RuntimeError as exc:
                log_stage_done(
                    "models",
                    "compute",
                    "tree_resolve",
                    started_at,
                    failed=True,
                )
                _TREE_RESOLVE_ERROR_CACHE[key] = str(exc)
                raise
            log_stage_done(
                "models",
                "compute",
                "tree_resolve",
                started_at,
                nodes=len(result.by_name),
            )
            _TREE_RESOLVE_CACHE[key] = result
            self._tree_resolve = result
            return result

    @computed_field(repr=False)
    @property
    def config_plan(self) -> ConfigPlan:
        with _CACHE_LOCK:
            if self._config_plan is not None:
                return self._config_plan
            key = self._cache_key()
            cached = _CONFIG_PLAN_CACHE.get(key)
            if cached is not None:
                self._config_plan = cached
                return cached
            s = self.settings
            started_at = log_stage_start(
                "models",
                "compute",
                "config_plan",
                nodes=len(self.tree.nodes),
                regs=len(self._regmodel),
            )
            result = build_config_plan(
                self.tree,
                self._reg_index,
                s,
                self.tree_resolve,
                self.extra_regs,
            )
            log_stage_done(
                "models",
                "compute",
                "config_plan",
                started_at,
                instances=len(result.instances),
                steps=len(result.steps),
            )
            _CONFIG_PLAN_CACHE[key] = result
            self._config_plan = result
            return result

    @property
    def header_regs(self) -> List[Reg]:
        with _CACHE_LOCK:
            if self._header_regs is not None:
                return list(self._header_regs)
            key = self._cache_key()
            cached = _HEADER_REGS_CACHE.get(key)
            if cached is not None:
                self._header_regs = cached
                return list(cached)
            started_at = log_stage_start(
                "models",
                "compute",
                "header_regs",
                regs=len(self._regmodel),
            )
            result = list(
                collect_used_regs(
                    self._reg_index,
                    self.config_plan,
                )
            )
            log_stage_done(
                "models",
                "compute",
                "header_regs",
                started_at,
                regs=len(result),
            )
            _HEADER_REGS_CACHE[key] = result
            self._header_regs = result
            return list(result)

    @computed_field(repr=False)
    @property
    def header_address_plan(self) -> HeaderAddressPlan:
        with _CACHE_LOCK:
            if self._header_address_plan is not None:
                return self._header_address_plan
            key = self._cache_key()
            cached = _HEADER_ADDRESS_PLAN_CACHE.get(key)
            if cached is not None:
                self._header_address_plan = cached
                return cached
            result = build_header_address_plan(
                self.header_regs,
                reg_base_offset=self.settings.reg_base_offset,
                header_guard=self.settings.header_guard,
            )
            _HEADER_ADDRESS_PLAN_CACHE[key] = result
            self._header_address_plan = result
            return result

    @field_serializer("config_plan")
    def _serialize_config_plan(self, plan: ConfigPlan) -> dict[str, object]:
        return {
            "code": {
                "definitions": plan.code.definitions,
                "calls": plan.code.calls,
                "after_calls": plan.code.after_calls,
            },
            "steps": [
                {"c_config_step_lines": step.c_config_step_lines} for step in plan.steps
            ],
        }

    @field_serializer("header_address_plan")
    def _serialize_header_address_plan(self, plan: HeaderAddressPlan) -> dict[str, object]:
        return {
            "reg_base_macro": plan.reg_base_macro,
            "reg_base_hex": plan.reg_base_hex,
            "regs": [
                {"reg": {"addr_macro": item.reg.addr_macro}, "addr_expr": item.addr_expr}
                for item in plan.regs
            ],
        }

    def _resolve_debug_path(self, value: str | None) -> Path | None:
        if not value:
            return None
        path = Path(value)
        if path.is_absolute():
            return path
        base = self._yaml_dir
        if base is None:
            ralf_path = Path(self.ralf)
            if not ralf_path.is_absolute():
                ralf_path = Path(__file__).resolve().parent / ralf_path
            base = ralf_path.parent
        return base / path

    @classmethod
    def model_validate_with_yaml_dir(
        cls,
        obj: object,
        *,
        yaml_dir: Path | str | None = None,
    ) -> Models:
        ctx = {"yaml_dir": str(yaml_dir)} if yaml_dir is not None else None
        return cls.model_validate(obj, context=ctx)
