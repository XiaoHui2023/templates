# pll_mini

## 示例

```yaml
ralf: example/normal.ralf
nodes:
  xtal:
    kind: source
    freq: 24000000
  pll_sc:
    kind: pll
    source: xtal
    pll_kind: sc
    freq: 60000000
    regs:
      lock: blk_pll_sc.stat.lock
      vocpd: blk_pll_sc.pd.vocpd
      postdivpd: blk_pll_sc.pd.postdivpd
      dsmpd: blk_pll_sc.pd.dsmpd
      pd: blk_pll_sc.pd.pd
      bypass: blk_pll_sc.pd.bypass
      refdiv: blk_pll_sc.div.refdiv
      postdiv2: blk_pll_sc.div.postdiv2
      postdiv1: blk_pll_sc.div.postdiv1
      fbdiv: blk_pll_sc.div.fbdiv
  clk_out:
    kind: clk
    source: pll_sc
    freq: 60000000
settings:
  main_fn: chip_pll_config
```

## 数据结构

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `ralf` | `str` | | RALF 文件路径。 |
| `ralf_include_dirs` | `list[str]` | `[]` | RALF 引用其它文件时的额外搜索目录。 |
| `nodes` | `dict[str, Node]` | | 节点表，键为节点名。 |
| `extra_regs` | `list[ExtraRegEntry]` | `[]` | 附加寄存器字段。 |
| `settings` | `Settings` | `{}` | 全局选项。 |

### Settings

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `main_fn` | `str` | `pll_mini_config` | 配置入口 C 函数名。 |
| `header_guard` | `str` | `PLL_MINI_H` | 头文件 include guard。 |
| `source_guard` | `str` | `PLL_MINI_C` | 源文件 include guard，避免被多次 include。 |
| `gate_reg_high_means_open` | `bool` | `false` | 门控寄存器写 1 是否表示打开。 |
| `div_reg_high_means_reset` | `bool` | `false` | div 的 rst 写 1 是否表示复位。 |
| `dto_reg_high_means_reset` | `bool` | `false` | dto 的 rst 写 1 是否表示复位。 |
| `pll_sc_fbdiv_min` | `int` | `16` | 允许 PLL SC FBDIV 下限。 |
| `pll_sc_fbdiv_max` | `int` | `84` | 允许 PLL SC FBDIV 上限。 |
| `solve_timeout_ms` | `int` | | 定向搜索求解超时，毫秒。 |
| `debug_consolver_smt_path` | `str` | | 调试用 SMT-LIB 输出路径；相对路径按输入 YAML 所在目录解析。 |
| `period_tolerance` | `float` | `0.01` | 分频求解相对频率容差。 |
| `reg_base_offset` | `int` | `0` | 寄存器整体偏移地址。 |

配置函数返回 `0` 表示成功。读完预算仍未锁定时返回 `-1`，不执行后续寄存器步骤，也不撤销已完成的写入。预算按读取次数计算，不是墙钟超时；调用者应检查返回值。

### 寄存器模型路径

寄存器路径按 `.` 分隔，可指定比特范围。

| 写法 | 含义 |
| --- | --- |
| `blk.field` | 整个 field |
| `blk.field[1]` | 仅 bit 1 |
| `blk.field[3:0]` | 从 bit 0 起连续 4 位 |

### 前级引用

没有命名输出的节点直接写节点名；有命名输出时写 `节点名[输出名]`。目标时钟也能作为前级，填写的 `freq` 仍参与求解。

| 写法 | 含义 |
| --- | --- |
| `osc` | 通常写法，单路输出前级 |
| `pll_inno[0]` | 多路输出前级，输出名为 `0` |

### Nodes

`kind` 必须与插件名相同。缺少类型报 `missing_kind`，未注册类型报 `unknown_kind`，两者都会指出节点；`exclude: true` 不跳过类型检查。未声明的顶层、设置和节点字段不参与生成；已声明的字段仍需满足类型和范围要求。

`nodes` 的字典键是节点名，节点体不填写 `name`。节点值为 `null` 或配置 `exclude: true` 时省略；其它节点不能引用被省略的节点。

节点频率用 `freq`，单位 Hz。节点可附加说明字段，例如 `description`，不影响生成。

| 公共字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `kind` | `str` | | 插件名。 |
| `freq` | `int` | | 频率，单位 Hz；时钟目标省略或填写负值时不限制频率。 |
| `exclude` | `bool` | `false` | 排除节点。 |

### ExtraRegEntry

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `path` | `str` | | 寄存器模型路径，按 `.` 分隔，可带比特范围。 |
| `value` | `int` | | 字段写入值。 |

### Node - source

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `kind` | `str` | | `source` 或 `source_pad`。 |
| `freq` | `int` | | 典型频率，单位 Hz；应大于 0。 |

### Node - pll

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `kind` | `str` | `pll` | |
| `freq` | `int` | | 典型频率，单位 Hz。 |
| `source` | `str` | | 参考时钟前级引用；配置 `regs` 时必填。 |
| `pll_kind` | `str` | | `kind: pll` 取 `TCI`、`SC` 或 `DW`。 |

省略 `regs` 时只使用节点给定的频率，不配置此 PLL。填写 `regs` 时必须给齐对应类型的角色。

#### tci

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `regs.lock` | `str` | | PLL lock 状态位。 |
| `regs.bypass` | `str` | | bypass 开关。 |
| `regs.pwrdn` | `str` | | 掉电控制。 |
| `regs.reset` | `str` | | 复位控制。 |
| `regs.clkod` | `str` | | 输出分频系数。 |
| `regs.clkf` | `str` | | 反馈倍频系数。 |
| `regs.clkr` | `str` | | 参考分频系数。 |
| `regs.bwadj` | `str` | | 环路带宽调节。 |

#### sc

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `regs.lock` | `str` | | PLL lock 状态位。 |
| `regs.vocpd` | `str` | | VCO 掉电。 |
| `regs.postdivpd` | `str` | | 后级分频掉电。 |
| `regs.dsmpd` | `str` | | ΔΣ 调制掉电。 |
| `regs.pd` | `str` | | 掉电控制。 |
| `regs.bypass` | `str` | | bypass 开关。 |
| `regs.refdiv` | `str` | | 参考分频系数。 |
| `regs.postdiv2` | `str` | | 后级分频 2 系数。 |
| `regs.postdiv1` | `str` | | 后级分频 1 系数。 |
| `regs.fbdiv` | `str` | | 反馈分频系数。 |

#### dw

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `regs.lock` | `str` | | PLL lock 状态位。 |
| `regs.fbdiv` | `str` | | 反馈分频系数。 |
| `regs.prediv` | `str` | | 前级分频系数。 |
| `regs.reset` | `str` | | 复位控制。 |
| `regs.pwron` | `str` | | 上电控制。 |
| `regs.shift` | `str` | | 频点偏移。 |
| `regs.bypass` | `str` | | bypass 开关。 |
| `regs.divvcor` | `str` | | VCO 分频系数。 |
| `regs.r` | `str` | | R 分频系数。 |
| `regs.p` | `str` | | P 分频系数。 |
| `regs.divvcop` | `str` | | VCO 后级分频系数。 |
| `regs.enr` | `str` | | R 通道使能。 |
| `regs.enp` | `str` | | P 通道使能。 |

#### inno

固定两路输出，组内共用 **lock**、**pd**、**refdiv**、**fbdiv**，每路各有 **postdiv1**、**postdiv2**。求解按实际分频 1～7 搜系数；写入 **postdiv1**、**postdiv2** 寄存器时为实际分频减 1，分频为 1 时写入 0。

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `regs.lock` | `str` | | PLL lock 状态位。 |
| `regs.pd` | `str` | | 掉电控制。 |
| `regs.refdiv` | `str` | | 参考分频系数。 |
| `regs.fbdiv` | `str` | | 反馈分频系数。 |
| `regs.postdiv1[0]` | `str` | | 第 0 路后级分频 1 寄存器写入值，0～6。 |
| `regs.postdiv2[0]` | `str` | | 第 0 路后级分频 2 寄存器写入值，0～6。 |
| `regs.postdiv1[1]` | `str` | | 第 1 路后级分频 1 寄存器写入值，0～6。 |
| `regs.postdiv2[1]` | `str` | | 第 1 路后级分频 2 寄存器写入值，0～6。 |

### Node - clk

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `kind` | `str` | `clk` | |
| `freq` | `int` | | 典型频率，单位 Hz；省略表示不指定频率约束。 |
| `source` | `str` | | 前级引用。 |

### Node - gate

gate 固定开启，`open` 不改变门控状态；寄存器开启极性由 `gate_reg_high_means_open` 指定。

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `kind` | `str` | `gate` | |
| `source` | `str` | | 前级引用。 |
| `reg` | `str` | `""` | 门控寄存器模型路径。 |

### Node - div

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `kind` | `str` | | `div_div`、`div_dto` 或 `div_div_r`。 |
| `source` | `str` | | 前级引用。 |
| `ratio` | `int` | | 固定分频比，不配置寄存器；`div_div_r` 必填，`div_dto` 上限为 64。 |
| `init_ratio` | `int` | | 可编程初始分频比，不与 `ratio` 共用；同时填写 `regs`。 |
| `regs` | `dict` | `{}` | 键由插件决定；`div_div_r` 保持为空。 |

#### div / div_n

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `regs.rst` | `str` | 复位位。 |
| `regs.load` | `str` | 可选。硬件直接采纳写入的分频值时省略。 |
| `regs.div` | `str` | 写入分频比减一。绑定字段或位片支持 1 到 30 位；3 位允许分频比 1 到 8，14 位允许 1 到 16384。 |

#### dto / dto_n

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `regs.rst` | `str` | 复位位。 |
| `regs.load` | `str` | 可选。硬件直接采纳写入的步进值时省略。 |
| `regs.bypass` | `str` | bypass 位。 |
| `regs.step` | `str` | 步进控制。 |

### Node - inv

反相器仅作频率透传，不写寄存器。

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `kind` | `str` | | `inv` 或 `inv_cell`。 |
| `source` | `str` | | 前级引用。 |

### Node - mux

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `kind` | `str` | `mux` | `mux` 或 `inv_mux`。 |
| `source` | `dict[str, str]` | `{}` | 非负整数输入编号到前级引用的映射。 |
| `sel` | `int` | | 固定输入编号，不配置选择寄存器。 |
| `init_sel` | `int` | | 可编程初始输入编号，不与 `sel` 共用；同时填写 `reg`。 |
| `reg` | `str` | `""` | 选择寄存器模型路径。 |

### Node - cell

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `kind` | `str` | `cell` | |
| `cell_kind` | `str` | `cell` | 任意非空字符串，仅作配置记录。 |
| `source` | `str` | | 前级引用。 |

### Node - clk_div_with_clken

三个输出为 `clk_arm_core`、`hclk`、`hclken`。核心输出与 `source` 同频；后两路同频，共用分频比 `ratio`，取 2、3、4、6，可省略交给求解器。寄存器编码分别为 0、2、4、8。

`reg` 可指定分频控制字段；或使用 `regs.div` 并可选 `regs.rst`、`regs.load`。`reg` 与 `regs.div` 同时填写时必须相同。引用输出示例：`bus[hclk]`。

### 固定分频与三路选择

`div2`、`div3`、`div32`、`div824` 分别固定除以 2、3、32、824，只需填写 `source`；不能填写 `ratio`、`init_ratio`、`unfix_ratio` 或绑定寄存器。`eth_div` 的分频比为 1 到 64；`scan_mode: true` 时直通输入。绑定六位 `regs.div` 后，普通寄存器数组写入分频比减一。

`clk_mux_3to3` 接收三个编号输入，输出为 `0`、`1`、`2`。`sel` 或 `scan_sel` 的低到高三组两位分别选择对应输出，编码 0、1、2/3 分别选择输入 0、1、2。绑定六位 `reg` 或 `regs.reg` 时，使用 `sel` 指定数组写值，也可省略让求解器选择；`scan_sel` 只用于无寄存器的固定场景。

### 双输出 PLL 与端口命名

`pll2` 的 `pll_kind` 取 `INNO` 或 `DW`，默认端口为 `0`、`1`。用 `output_config` 为每路填写 `freq`；共用频率时可只填节点级 `freq`。INNO 可通过 `regs` 与 `output_regs` 绑定公共字段和各路后分频字段，各路填写不同的 `group_id`。DW 使用一套共享的 `regs` 和一个参考时钟，两路共用反馈分频值，分别写入 `p`、`r`。不绑定寄存器时，频率描述已配置的输出。

节点体不填写 `output` 或 `outputs`。用 `settings.plugin.<插件名>.outputs` 按通道顺序改名，不改变通道数和分频关系。双路 PLL 的设置名为 `pll_inno` 或 `pll_dw`；三路节点使用各自的插件名。

### 与 Clock Tree 共用的节点

`div`、`div_n`、`div_n16` 都使用整数分频，向 `regs.div` 写入分频比减一。分频范围取决于实际绑定的字段或位片，而不是类型名；支持 1 到 30 位。`dto_n` 使用 DTO 编码，分频比为 1 时写 `bypass=1`、`step=0`。这些节点绑定寄存器后，`ratio` 表示必须写入的分频比；不绑定时表示固定分频。

`clockmux` 接收输入 0 和 1；`mux2` 可以只接输入 0。`mux4` 至少接两路，保留 0 到 3 中实际连接的编号，不重新编号。无寄存器时 `sel` 表示固定选择；绑定 `reg` 或 `regs.reg` 后，`sel` 表示启动时必须写入的编号。

`clock` 是目标时钟，`pad_source` 是无上游的 PAD 时钟源，`occ_clk_cell` 只传递频率，不配置 OCC 模式。

`inv_mux` 是选择器。只给一个字符串 `source` 时沿用固定输入 0；有多个输入时按编号选择，绑定 `reg` 或 `regs.reg` 后生成写入。

### C 配置范围

生成的 C 只包含 PLL 配置和普通寄存器数组。普通设备的配置值进入同一个数组；同一寄存器的字段合并后写一次。上游时钟由平台提前启动，普通节点不生成上游启停、切换等待或读回流程。

`pll_mini_config()` 先写 PLL 寄存器，再写普通寄存器数组；返回 0 只表示已完成写入，不表示 PLL 已锁定。生成的 C 不包含固定延时或锁定轮询，旧的 `lock_poll_attempts` 不再生效。平台在使用输出时钟前统一确认 PLL 已锁定；如果下一级 PLL 只能在参考时钟锁定后配置，平台按依赖分组启动。
