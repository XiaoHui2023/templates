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
| `lock_poll_attempts` | `int` | `10000` | 每个 PLL 最多读取锁定位的次数。 |
| `debug_consolver_smt_path` | `str` | | 调试用 SMT-LIB 输出路径；相对路径按输入 YAML 所在目录解析。 |
| `period_tolerance` | `float` | `0.01` | 分频求解相对频率容差。 |
| `reg_base_offset` | `int` | `0` | 寄存器整体偏移地址。 |

配置函数返回 `0` 表示成功。读完预算仍未锁定时返回 `-1`，不执行后续寄存器步骤，也不撤销已完成的写入。预算按读取次数计算，不是墙钟超时；调用者应检查返回值。

### 寄存器模型路径

寄存器路径按 `.` 分隔，可指定比特范围。字段切片换算到寄存器后的位号限于 `0..31`。连线错误指向引用字段，寄存器绑定错误指向 `reg`、`regs` 或附加寄存器项，并列出 RALF 入口。能定位到导入文件的字段会显示文件名。`settings.strict_ralf_access: true` 按实际读写操作检查 RALF 权限，需要支持 `flat-binding` 的 `ralfconv`。读取接受 `ro` 或 `rw`，直接写入接受 `wo` 或 `rw`，读改写要求 `rw`。这些条件也适用于同地址其他 RALF 路径中与目标位重叠的字段。读改写还要求该地址下其余已声明字段可读。默认不检查权限；开启后，受检字段缺少权限声明或使用不支持的权限时会报错。

| 写法 | 含义 |
| --- | --- |
| `blk.field` | 整个 field |
| `blk.field[1]` | 仅 bit 1 |
| `blk.field[3:0]` | 从 bit 0 起连续 4 位 |

### 前级引用

前级引用使用 `nodes` 中的原键，保留斜杠和换行。多路输出在节点名后加 `[输出名]`。

`kind: from` 只连线，不能设置 `freq` 或绑定寄存器。单路输出时，`source` 填前级引用；具名输出时，`source` 的键与 `outputs` 一一对应。排除时钟时，同一虚拟节点上仍有正常时钟使用的端口不受影响。

| 写法 | 含义 |
| --- | --- |
| `osc` | 通常写法，单路输出前级 |
| `pll_inno[0]` | 多路输出前级，输出名为 `0` |

### Nodes

类型直接使用插件名：`source`、`source_pad`、`pll_tci`、`pll_sc`、`pll_dw`、`pll_inno`、`div_div`、`div_dto`、`div_div_r`、`inv`、`inv_mux`、`inv_cell`、`gate`、`mux`、`cell`、`clk`、`clk_div_with_clken`、`from`。原有 family 加子类型的节点写法仍可用；不支持旧 `tree` 外层。节点校验按字段列出未注册类型、无效子类型和其它输入错误。

`nodes` 的字典键决定节点名，节点体中的 `name` 不改变它。节点值为 `null` 或配置 `exclude: true` 时省略；其它节点不能引用被省略的节点。

节点顶层可附带任意未声明字段，例如 `notes` 或 `control_connections`，值可以是标量、对象、列表或 `null`。这些字段不参与求解，也不产生寄存器写入。用插件声明的 `reg` 或 `regs` 绑定寄存器。

| 公共字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `kind` | `str` | | 插件名或兼容的节点类型。 |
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
| `kind` | `str` | `source` | |
| `source_kind` | `str` | `source` | 取 `source`、`pad`。 |
| `freq` | `int` | | 典型频率，单位 Hz；应大于 0。 |

### Node - pll

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `kind` | `str` | `pll` | |
| `freq` | `int` | | 典型频率，单位 Hz。 |
| `source` | `str` | | 参考时钟前级引用。 |
| `pll_kind` | `str` | | 取 `tci`、`sc`、`dw`、`inno`。`inno` 固定两路输出。 |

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

gate 在本工具中必定开启，不接受 `open` 字段；寄存器开启极性由 `gate_reg_high_means_open` 指定。

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `kind` | `str` | `gate` | |
| `source` | `str` | | 前级引用。 |
| `reg` | `str` | `""` | 门控寄存器模型路径。 |

### Node - div

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `kind` | `str` | `div` | |
| `div_kind` | `str` | `div` | 取 `div`、`div_n`、`dto`、`dto_n`、`div_r`。 |
| `source` | `str` | | 前级引用。 |
| `ratio` | `int` | | 固定分频比，不配置寄存器。`div_r` 必填；`dto`、`dto_n` 的固定比值上限为 64。 |
| `max_ratio` | `int` | 64 | 仅用于 `div`、`div_n`，限制固定、初始和求解的分频比。有寄存器时，写入 `regs.div` 的值是分频比减 1，不得超过字段能表示的范围。 |
| `init_ratio` | `int` | | 可编程初始分频比，不与 `ratio` 共用；同时填写 `regs`。 |
| `regs` | `dict` | `{}` | 键由 `div_kind` 决定。有 `source` 且未填写 `ratio` 时必填。`div_r` 保持为空。 |

#### div / div_n

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `regs.rst` | `str` | 复位位。 |
| `regs.load` | `str` | 可选。硬件直接采纳写入的分频值时省略。 |
| `regs.div` | `str` | 分频系数。 |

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
| `kind` | `str` | `inv` | |
| `inv_kind` | `str` | `inv` | 取 `inv`、`inv_mux`、`inv_cell`。 |
| `source` | `str` | | 前级引用。 |

### Node - mux

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `kind` | `str` | `mux` | |
| `source` | `dict` | `{}` | 用非负整数或整数字符串指定输入编号，每个编号只出现一次。 |
| `sel` | `int` | | 固定输入编号，不配置选择寄存器。 |
| `init_sel` | `int` | | 可编程初始输入编号，不与 `sel` 共用；同时填写 `reg`。 |
| `reg` | `str` | `""` | 选择寄存器模型路径。多输入且未填写 `sel` 时必填。 |

### Node - cell

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `kind` | `str` | `cell` | |
| `cell_kind` | `str` | `cell` | 任意非空字符串，仅作配置记录。 |
| `source` | `str` | | 前级引用。 |

### Node - clk_div_with_clken

`clk_arm_core` 与 `source` 同频，不要求配置分频比或分频寄存器。`hclk`、`hclken` 同频；使用任一路时，填写固定 `ratio` 或绑定分频寄存器。`ratio` 取 2、3、4、6，寄存器编码分别为 0、2、4、8。

`reg` 可指定分频控制字段；或使用 `regs.div` 并可选 `regs.rst`、`regs.load`。`reg` 与 `regs.div` 同时填写时必须相同。引用输出示例：`bus[hclk]`。
