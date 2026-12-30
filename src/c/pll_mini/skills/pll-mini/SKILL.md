---
name: pll-mini
description: 用 pll_mini 编写或检查单套时钟初始化配置，从 YAML 和 RALF 生成 C，或定位输入、寄存器绑定与求解错误。
---

# pll_mini

## 配置

以 [字段说明](../../README.md) 和 [可运行示例](../../example/normal.yaml) 为准。每次生成只处理一套配置；`ralf`、`nodes`、`extra_regs` 和 `settings` 保持在顶层。不同配置分别生成，不使用 `clock_tree` 的多配置结构。

检查 `source` 引用、`kind` 和以 Hz 表示的 `freq`，按插件契约验证寄存器字段及位宽。需要指定写入值时，区分固定接线与可编程控制；遇到同频的多个来源，明确选哪一路，不能用频率代替来源。涉及排除路径或共享寄存器时，读 [初始化规则](../../initialization.md)。

## 生成

在模板仓库根目录运行；`jinja-build` 替换为当前可用的生成器入口。使用未占用的输出目录，避免误读旧结果。

```sh
jinja-build -t src/c/pll_mini -i src/c/pll_mini/example/normal.yaml -o out/pll_mini-normal
```

确认命令成功退出，并检查新生成的 `pll_mini.c` 和 `pll_mini.h`。检查目标时钟的来源、分频写值和需要保留的寄存器；生成成功不等于实机验证。

## 排查失败

先看失败阶段和节点名。输入或寄存器绑定有误时修正对应字段；`[solve/unsat]` 查冲突节点、字段和保存的诊断 JSON，`[solve/unknown]` 不等于无解。定位、导出与重跑命令见 [求解诊断](../../consolver.md)。不通过删除目标、放宽容差或更换同频来源来掩盖配置错误。

## 同步节点

跟随 `clock_tree` 的节点时，比较实际选路、寄存器编码和写入顺序，不用同名注册代替行为验证。上游时钟由平台提前启动，`gate` 固定开启；每次仍只生成一套配置。普通节点只贡献合并到数组的字段，PLL 节点只在已有 PLL 配置段写寄存器。固定延时和统一确认锁定由平台启动流程处理，生成的 C 不做时序等待。
