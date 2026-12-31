# 输入配置

根对象包含 `settings`、`nodes` 和 `configurations`。节点与运行配置可分别保存，再用 `!include` 引入。

## 示例

```yaml
settings:
  class_regmodel: chip_regmodel

nodes:
  osc:
    kind: source

  gate_cpu:
    kind: gate
    source: osc
    reg: clk_ctrl.cpu_gate

  clk_cpu:
    kind: clk
    source: gate_cpu
    path: dut.clk_cpu

configurations:
  "":
    osc: {freq: 24000000}
    gate_cpu: {open: 1}
    clk_cpu: {freq: 24000000}
  idle:
    osc: {freq: 24000000}
    gate_cpu: {open: 0}
    clk_cpu: {enabled: 0}
```

## 数据结构

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `settings` | `Settings` | 默认设置 | 全局选项。 |
| `nodes` | `dict[str, Node]` | | 按名字管理的节点。 |
| `configurations` | `dict[str, dict[str, dict]]` | `{"": {}}` | 后缀 → 节点名 → 运行参数。 |

### Configurations

- 推荐用 `""` 表示默认配置，生成 `clk_tree_apply_config(tree)`。键 `idle` 生成 `clk_tree_apply_config_idle(tree)`；函数前缀随 `class_prefix` 变化。键只用 SystemVerilog 标识符允许的字符。
- 各套配置互相独立，命名配置不继承空键。切换时，若某个节点参数出现在其他配置而未出现在当前配置，该参数恢复插件默认值。每套配置都要提供固定控制所需的值。
- 参数类型、节点名、输出名和插件字段都在生成前检查。不能引用已排除的节点，也不能填 `kind`、`source`、`reg`、`regs`、`group_id` 等结构字段。
- 所有函数在 `configurations.sv`，只赋值，不绑定寄存器、不采样、不求解、不写硬件。[调用顺序](model/README.md)。

### Settings

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `class_prefix` | `str` | `clk_tree_` | 类型名前缀。 |
| `class_regmodel` | `str` | `""` | 寄存器模型类型名。 |
| `direct_config` | `bool` | `false` | 启用独立的纯寄存器配置用法。 |
| `min_freq_hz` | `int` | `15000` | 允许最低频率，单位 Hz。 |
| `max_freq_hz` | `int` | `5000000000` | 允许最高频率，单位 Hz。 |
| `active_cycles` | `int` | `1` | 活动判定周期数。 |
| `stable_cycles` | `int` | `3` | 稳定判定周期数。 |
| `period_tolerance` | `float` | `0.02` | 周期相对误差。 |
| `duty_min` | `float` | `48.0` | 占空比下限。 |
| `duty_max` | `float` | `67.0` | 占空比上限。 |
| `duty_tolerance_pct` | `float` | `0.05` | 占空比容差。 |
| `plugin` | `dict[str, dict]` | `{}` | 节点插件的全局选项。 |

`settings` 下的通用字段对整棵树生效；`settings.plugin.<作用域>` 下的字段只由使用该作用域的插件读取。例如 `pll_sc.fbdiv_max` 只影响 SC PLL，`pll.lock_timeout_us` 由各 PLL 共用，`mux` 的切换预算也供三路 MUX 使用。作用域不一定等于节点的 `kind`，默认值无需重复填写。

### 前级引用

| 写法 | 含义 |
| --- | --- |
| `pll_cpu` | 单输出前级。 |
| `pll_cpu[core]` | 多输出节点的 `core` 输出组。 |
| `{ "0": "xtal", "1": "pll_cpu" }` | 按输入端口键指定多个前级。 |

节点键可写成 `clock_pll_0/axi`。引用它时使用原键；引用它的具名输出时写 `clock_pll_0/axi[core]`。生成的 SV 成员名使用下划线，名字或路径宏重复时报告冲突。

### 寄存器模型路径

| 写法 | 含义 |
| --- | --- |
| `blk.field` | 整个字段。 |
| `blk.field[1]` | 单个比特。 |
| `blk.field[7:0]` | 连续位段。 |

### Node

顶层、`settings` 和 `nodes` 可附带不参与生成的元数据。旧 `nodes.<name>.freq`、`sel`、`ratio` 等运行值会被忽略，逐输出的旧运行值也一样；应移到 `configurations.<后缀>.<节点>`。不要将配置字典当成备注区。

直接引入外部节点文件时，每个 `kind` 必须精确匹配已注册的同名插件。旧的 `strict_kinds`、`kind_aliases` 已不是输入字段，和其他未知字段一样被忽略，不能关闭校验或改写 `kind`。确实没有插件时先实现并登记。寄存器绑定按节点或输出填写 `reg`、`regs` 或 `output_regs`，不从 `control_connections` 推断。

参见[外部节点接入](node/imports.md)：如何登记同名插件、连接多输出，以及如何声明固定选择与分频。

频率字段为 `freq`，单位 Hz。旧拼写 `frequence`、`unfix_frequence` 在配置字典中会报错。

未注册的 `kind` 报 `unknown_node_kind`，已注册但缺同名 SV 模板报 `missing_sv_plugin`，缺少 `kind` 则报必填字段错误。错误定位包含节点键，生成不会继续。自定义 SV 成员需要通过同名插件声明，不能靠附加字段透传。

#### 公共字段

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `kind` | `str` | | 节点插件名。 |
| `exclude` | `bool` | `false` | 排除该节点，不生成实例、接口和寄存器绑定。 |
| `source` | `str` / `dict[str, str]` | | 前级引用；前级声明输出组时写 `节点[输出组]`。 |
| `output_aliases` | `dict[str, str]` | `{}` | 下游 `source` 引用别名到正式输出组，不新增输出或 owner。 |
| `path` | `str` | | 信号测量路径。 |
| `in_path`、`out_path` | `str` | | 默认输入、输出路径。 |
| `in_paths`、`out_paths` | `dict[str, str]` | `{}` | 具名端口路径。 |
| `reg` | `str` | | 默认寄存器模型路径。 |
| `regs` | `dict[str, str]` | `{}` | 具名寄存器模型路径。 |
| `output_regs` | `dict[str, dict[str, str]]` | `{}` | 按输出组覆盖的寄存器路径。 |
| `output_config` | `dict[str, dict]` | `{}` | 此处只读逐输出的结构属性，如 INNO 的 `group_id`；运行目标写在各套配置的 `output_config`。 |

`reg` 是 `regs.reg` 的简写。同一节点只需填写一种；两者同时填写时必须指向同一字段和位段，例如 `ctrl.sel[2]` 与 `ctrl.sel[2:2]` 等价。合法的 `output_regs` 仍可按输出组覆盖节点级绑定。

#### 运行参数

下表字段直接写在每套配置的节点名下。逐输出值写入该节点的 `output_config`，覆盖本套的节点级值。设备型号 `pll_kind` 和 INNO `group_id` 仍写在 `nodes`。原显示字段 `cell_kind` 仅按普通元数据忽略。

| `kind` | 字段 |
| --- | --- |
| `source`、`source_pad`、`pad_source` | `freq`；`pad_source` 不填上游 `source` 或寄存器 |
| `pll`、`pll2` | `freq`、`enabled` |
| `clk_mux_3to3` | `sel`、`scan_sel`、`external_sel`、`external_scan`，共享打包选择字段 |
| `eth_div` | `ratio`、`scan_mode`、`external_ratio`、`external_scan` |
| `clk`、`clock` | `freq`、`enabled`、`stable` |
| `cell`、`occ_clk_cell` | `freq`、`enabled`；`occ_clk_cell` 仅作直通观测 |
| `gate` | `open` |
| `mux`、`inv_mux`、`clockmux`、`mux2`、`mux4` | `sel`、`external_sel`、`external_scan`、`scan_sel` |
| `div_div`、`div`、`div_n`、`div_n16` | `ratio` |
| `div_div_r`、`div_dto`、`dto_n` | `ratio` |
| `div2`、`div3`、`div32`、`div824` | 分别固定为 2、3、32、824 分频，只指定一个上游 `source`，不配置寄存器或分频比 |
| `clk_div_with_clken` | `ratio`，可取 2、3、4 或 6 |
| `inv`、`inv_cell` | `inverted`，显式填写时固定极性 |

迁移 YAML 时，删除 `expected_activity`，不填替代字段。不能确认活动的输入会先观察，再决定是否探测。`fix_open: true` 改用 `open: 1`，`fix_close: true` 改用 `open: 0`，`fix_inverted: true` 改用 `inverted: true`。原来通过 `unfix_*` 放开的目标应省略，原来固定的目标应保留。例如，原先设置正频率再用 `unfix_freq: true` 允许任意频率但要求开启时，写 `enabled: 1`，不填 `freq`。

`stable: true` 且省略 enabled 时补 1；显式 enabled 小于等于 0 会报错。`exclude: true` 不等于关闭时钟；引用该节点的 source 连接会被忽略，其他节点和连接保留。

删除节点和场景里的字段 `low_power`。需要停钟时，给可控上游和端点分别配置目标，例如 gate 的 `open: 0` 与 clk 的 `enabled: 0`。名为 `low_power` 的整套配置仍可使用，名字不会触发 SV 的 `tree.low_power()`。

MUX 的合法选择来自 `source` 的实际键集合。例如只有 `"2"`、`"5"` 时，只能选 2 或 5。迁移时删除 `max_sel`；需要固定某一路时用 `sel`。

删除节点或场景中的 `check_duty`。占空比是否适用由输出插件判断；一次测试需要整体跳过时，在[测量请求](sequence/operation/check_measure/README.md)中关闭。

`inv_mux` 与 `mux` 使用相同的选择配置和检查，不执行反相检查；切换等待使用 `settings.plugin.mux`。

`clockmux` 必须提供选择号 0 和 1；`mux2` 也允许只接 0。`mux4` 从 0 到 3 中接入两到四路，保留原选择号，例如接入 0、2、3 时不能选择 1。这三个插件也使用 `settings.plugin.mux` 的切换等待设置。

## 固定节点与可编程节点

mux、gate 和分频器可以由寄存器控制，也可以接固定电平。固定节点填写 `sel`、`open` 或正数 `ratio`，不填寄存器，不解除对应固定要求。

```yaml
nodes:
  mux_fixed:
    kind: mux
    source: {"0": osc, "1": pll_cpu}

  mux_programmable:
    kind: mux
    source: {"0": osc, "1": pll_cpu}
    reg: clk_ctrl.cpu_sel

configurations:
  "":
    mux_fixed: {sel: 0}
    mux_programmable: {sel: 1}
```

可编程节点填写控制字段；`sel`、`open`、`ratio` 是目标，省略时由约束求解。只填部分寄存器会报错。多个整数分频节点共用同一寄存器字段时，同一套配置不能同时给它们指定不同的固定分频比。

| 节点 | 启用寄存器配置时必须绑定 | 可选寄存器 |
| --- | --- | --- |
| mux、inv_mux、clockmux、mux2、mux4、gate、可编程反相器 | `reg` | |
| div_div、div、div_n、div_n16 | `rst`、`div` | `load` |
| div_dto、dto_n | `rst`、`bypass`、`step` | `load` |
| clk_div_with_clken | `div` 或 `reg` | `rst`、`load` |
| `pll` / `SC` | `lock`、`vocpd`、`postdivpd`、`dsmpd`、`pd`、`bypass`、`refdiv`、`postdiv2`、`postdiv1`、`fbdiv` | |
| `pll2` / `INNO` | `lock`、`pd`、`postdiv1`、`refdiv`、`postdiv2`、`fbdiv` | |
| `pll2` / `DW` | 与单路 DW 相同的整组字段，仅通过节点级 `regs` 绑定一次 | |
| `pll` / `TCI` | `lock`、`bypass`、`pwrdn`、`reset`、`clkod`、`clkf`、`clkr`、`bwadj` | |
| `pll` / `DW` | `lock`、`fbdiv`、`prediv`、`reset`、`pwron`、`shift`、`bypass`、`divvcor`、`r`、`p`、`divvcop`、`enr`、`enp` | |

`div`、`div_n` 和 `div_n16` 都向 `div` 字段写入分频比减一。绑定寄存器时按实际字段或切片的有效位宽计算上限：宽度为 N 位时，最大分频比为 2 的 N 次方。公共整数分频实现支持 1 到 30 位，`div_n16` 的名称不要求字段是 16 位。`dto_n` 使用 `div_dto` 的步进编码、旁路和可选 `load` 控制。两组分别沿用 `settings.plugin.div_div`、`settings.plugin.div_dto`。

`div_div_r` 不支持寄存器，用 `ratio` 描述硬件的固定分频比。`div2`、`div3`、`div32`、`div824` 的分频比由插件固定，不填写 `ratio`。反相器不填寄存器时按 `inverted` 固定，省略为反相。PLL 不填寄存器时表示外部固定时钟，填写正频率或明确关闭；填写寄存器则必须提供对应型号的完整字段。全部节点均无需寄存器时，可以省略 `class_regmodel`。

## 插件设置

### mux 切换等待

`settings.plugin.mux`：

| 字段 | 默认值 | 说明 |
| --- | --- | --- |
| `switch_cycles` | `8` | 写 sel 后等待旧、新输入中最慢时钟的周期数。 |
| `switch_timeout_ns` | `1000000` | 等待预算上限，单位 ns；超过则报错，不继续写 sel。 |

`switch_cycles` 应覆盖目标 IP 的同步延迟；等待时间按旧、新输入中最慢的频率计算，不表示读取了硬件完成状态。

### DTO 配置

`settings.plugin.div_dto` 支持以下选项。

| 字段 | 默认值 | 说明 |
| --- | --- | --- |
| `reg_high_means_reset` | `false` | 复位高有效。 |
| `reset_on_config` | `false` | 每次配置前复位。 |
| `sync_wait_ns` | `200` | 复位和 load 同步等待时间，单位 ns，大于 0。 |
| `settle_ns` | `200` | flip 测量前的稳定等待时间，单位 ns。 |

`sync_wait_ns` 应覆盖目标 IP 的复位和 load 同步延迟，不表示读取了硬件完成状态。DIV/DTO 只在硬件写入数据即可生效时省略 `load`；绑定后保留显式提交。

### 其他插件设置

均写在 `settings.plugin.<作用域>` 下。模板只读取已注册作用域中声明的字段，其他作用域或字段不会传给插件。

| 作用域 | 字段 | 默认值 | 含义 |
| --- | --- | --- | --- |
| `divider` | `freq_tolerance` | `0.01` | 分频约束容差，支持 0.005、0.0005 等小数；不改变测量误差 |
| `div_div` | `reg_high_means_reset` | `false` | 复位高有效 |
| `div_div` | `reset_on_config` | `false` | 普通配置前复位 |
| `div_div` | `settle_ns` | `200` | flip 测量前等待时间，ns |
| `gate` | `reg_high_means_open` | `false` | 寄存器 1 表示打开 |
| `inverter` | `reg_high_means_inverted` | `true` | 寄存器 1 表示反相 |
| `inverter` | `settle_ns` | `100` | 配置极性后采样前等待时间，ns |
| `pll` | `lock_timeout_us` | `100` | 首次锁检查开始后的等待预算，us |

### SC PLL 搜索

`settings.plugin.pll_sc`：

| 字段 | 默认值 | 含义 |
| --- | --- | --- |
| `fbdiv_min` | `16` | 反馈分频下限 |
| `fbdiv_max` | `99` | 反馈分频上限 |
| `pfd_min_hz` | `12000000` | 鉴相频率下限，Hz |
| `vco_min_hz` | `800000000` | VCO频率下限，Hz |
| `vco_max_hz` | `1600000000` | VCO频率上限，Hz |
| `freq_tolerance` | `0.02` | 最优合法解允许的相对输出误差 |

边界应按目标 IP 设置；允许误差只判断可接受性，不降低最佳频率搜索精度。

### 共享寄存器

两个节点绑定同一寄存器字段及相同比特范围时，能否共享由插件的写入策略决定，不要求 `kind` 或输出频率相同。兼容的稳态写入者必须给出相同编码；不兼容的绑定在写寄存器之前报 `REG_SHARE`。扫描旁路下不写选择字段的 MUX 不占用该字段。

共用同一选择位的普通 MUX 可各自保持 `source`：例如两者都选择编码 `1`，但各自的 `source[1]` 可以是不同的时钟。切换前等待所有参与节点的旧、新输入，选择位只写一次，各节点按自己的输入周期完成切换。若只是给同一个物理输出取另一个名字，仍应引用同一节点，不要新增一份控制描述。模板不会根据寄存器绑定推断两份拓扑是同一器件。

MUX 的选择字段、PLL 的复位和编程字段不能由多个独立控制者写入，即使目标编码相同。若旧配置让两个 PLL 各自写同一个复位位，需由一个控制者负责该位，或分别绑定各自的复位字段。双输出 PLL 在同一个节点内保留原有控制关系。只读状态允许共享。

串联的两个 gate 可以绑定同一个开关位，各自保留逻辑节点和测点。两者必须同开或同关；配置计划只执行一次最终写入。关闭前仍会等待使用该时钟的配置动作结束。

### 输出组覆盖

多输出节点用 `output_config` 覆盖指定输出组，未覆盖的字段沿用节点顶层值。

### 输出端口

单输出节点用 `source: node` 引用。插件没有声明端口名时，按固定顺序用 `source: node[0]`、`source: node[1]` 引用；例如双路 PLL 和三路选择器。插件已声明名字时使用实际名字，例如 `source: divider[hclk]`，不会自动提供数字别名。

节点不得填写 `outputs` 或 `output`。项目器件接口先于模板更新时，可在 `settings.plugin.<插件>.outputs` 按通道顺序统一覆盖名字；每个使用该插件输出契约的节点都采用这组名字。覆盖只能改名，不能改变路数或调换实际通道。

| 配置作用域 | 默认输出 | 通道顺序 |
| --- | --- | --- |
| `settings.plugin.pll_inno.outputs` | `0`、`1` | INNO 两路 |
| `settings.plugin.pll_dw.outputs` | `0`、`1` | DW 双路 P、R；单路不受影响 |
| `settings.plugin.clk_mux_3to3.outputs` | `0`、`1`、`2` | 打包选择字段的低、中、高两位 |
| `settings.plugin.clk_div_with_clken.outputs` | `clk_arm_core`、`hclk`、`hclken` | 核心、总线、使能 |

`out_paths`、`output_config`、`output_regs` 按当前正式输出键填写；YAML 的数字键写成字符串，如 `"1"`。为旧下游引用保留名字时，`output_aliases` 只把旧引用指向现有输出，不改变正式键，不能遮蔽正式键或增加端口。

迁移旧节点时，删除节点的 `outputs`，按原顺序更新下游 `source` 和按输出键配置的字段。原三路 `out0/out1/out2` 按顺序迁移为 `0/1/2`；未覆盖名字时，双路 PLL 的第二项迁移到 `1`。

例如，同一项目的所有 INNO 实例需要暂时使用 `fast` 和 `slow` 时，在项目设置中填写一次，下游改用 `pll_audio[slow]`：

```yaml
settings:
  plugin:
    pll_inno:
      outputs: [fast, slow]
```

### PLL

`kind: pll` 是单路，省略 `outputs`，`pll_kind` 选 `DW`、`SC` 或 `TCI`。
`kind: pll2` 是双路，默认输出为 `0`、`1`，`pll_kind` 选 `INNO` 或 `DW`。
下游通过 `name[output]` 连线，物理观测路径使用同名 `out_paths`。可以只观测一路或不提供观测路径；如果两路都提供路径，两条路径必须不同。两路频率各自指定，单位 Hz。

```yaml
nodes:
  pll_audio:
    kind: pll2
    pll_kind: INNO

configurations:
  "":
    pll_audio:
      freq: 480000000
      output_config:
        "1":
          freq: 240000000
```

PLL 节点的公开 `kind` 只有 `pll` 和 `pll2`。两者实例化各自同名的 SV 插件，`pll_kind` 只选择该插件的型号参数。`pll_dw` 等名称是内部实现，不可用作节点类型。生成树不会沿用对内部 PLL 类的 UVM 工厂覆盖；需要覆盖时按类型使用生成树里的 `pll#(...)` 或 `pll2#(...)` 专门化类，覆盖类也继承相同的专门化类。`div32` 的工厂覆盖同样以 `div32` 为目标，而不是 `div_div_r`。

可编程单路 DW 按绑定字段的实际位宽约束 `fbdiv` 和 `p`。在模板输入的 `settings.plugin.pll_dw` 中，为本项目选用的 DW 器件设置 `vco_min_hz` 和 `vco_max_hz`（Hz，含边界），同类节点统一使用这组范围，不逐节点覆盖。两项一起填写；全部省略时不猜测硬件频段。同一作用域内的 `freq_tolerance` 是输出频率相对误差上限，缺省沿用 `settings.period_tolerance`，填 `0` 只接受精确频率。无解时，配置计划在任何写入前报错。

不必在设置里重复声明寄存器位宽：使用切片时先校验它完全落在 RAL 字段内，再采用切片宽度；绑定整个字段时从 RAL 字段获取。字段缺失或切片越界会在构建时钟树时停止。可选的 `fbdiv_max`、`p_max` 是器件允许的最大**编码值**（`p` 的实际分频比为 `p + 1`），只能进一步缩小候选范围，不能放宽实际绑定。留空时采用已有编码上限与实际宽度的交集。

下面的数值只示范配置格式，实际填写所用器件规格：

```yaml
settings:
  plugin:
    pll_dw:
      vco_min_hz: 1200000000
      vco_max_hz: 3200000000
      freq_tolerance: 0.02
```
两个可编程 DW 节点不能同时绑定同一组 `fbdiv`、`lock`、`pwron` 和 `reset` 字段。生成器报告相冲突的两个节点，不自动合并图节点或重写输出引用。

可编程 INNO 的两路使用不同的 `group_id`，其中一路匹配 `settings.plugin.pll_inno.primary_group`（默认 `"0"`）。两路共享锁定、供电、参考分频和反馈分频，各自绑定后分频。主组先配置，两路的最终开关状态必须一致。模板在写入前检查同一组公共分频参数能否在绑定字段的位宽内精确实现两路目标；无解时报错，不写入近似值。这是寄存器编码校验，不验证模拟工作范围。

同一组 INNO 公共控制字段只能归一个 `pll2` 节点。该节点的两个输出仍分别连接和观测；生成器不会合并输出，也不会把两个独立节点自动合并。

对于 DW，不填 `regs` 时保留原有固定频率观测用法。可编程节点需绑定一个参考时钟，并用节点级 `regs` 提供整组 DW 字段，不使用 `output_regs`。输出位置 0、1 始终对应 P、R；`output_config.<name>.freq` 可为两路设不同目标。两路共享开关状态，由 P 所代表的物理实例执行一次编程和锁定等待；两路下游都依赖这次锁定。同一组寄存器不得由另一个节点重复声明。

双路 DW 沿用单路 DW 的固定 `prediv=0`、`divvcop=0`、`divvcor=0` 寄存器编码及寄存器写入顺序。联合搜索使用 `VCO = ref_hz * fbdiv`、`P = VCO / (p + 1)`、`R = VCO / (r + 1)`。器件范围和容差沿用 `settings.plugin.pll_dw`，其中 `p_max` 在双路模式同时限制两路后分频编码；求解还会分别考虑实际 `fbdiv`、`p`、`r` 字段位宽。两路都必须满足容差，否则在写入前报错，不回退到单路。

### 三路时钟选择

`clk_mux_3to3` 的 `source` 必须有三个编号键 `"0"`、`"1"`、`"2"`。输出固定为
`0`、`1`、`2`，可通过 `out_paths` 分别绑定，下游例如写 `select_bus[1]`。
三路分别使用 `sel[1:0]`、`sel[3:2]`、`sel[5:4]`。每路 `00` 选输入 0，`01` 选输入 1，`10` 和 `11` 都选输入 2。
例如 `sel: 36`（二进制 `10_01_00`）使三路分别选 0、1、2。

只填固定 `sel`、不绑定 `reg` 时，只建模，不写寄存器。绑定 `reg` 后，三路共同使用节点级的一个六位字段；即使指定了固定 `sel`，当前值与目标不同时也会一次写入整个字段。切换时保证三个输入可用，等待复用 `settings.plugin.mux` 的预算。外部测试已进入扫描模式时，可用 `scan_sel` 描述已知的打包路由，不同时指定 `sel` 或寄存器。模板不驱动扫描选择，也不根据延时推断无毛刺。

### 受控分频

`eth_div` 接收一个默认 `source`，只有一个时钟输出。显式 `ratio` 为实际分频比（1 到 64），不是编码；绑定 `regs.div` 时写入六位 `ratio - 1`。编码 0 旁路输入。外部模式已经确定时，可只写 `ratio`，不绑定寄存器；扫描场景可单独写 `scan_mode: true`，按直通检查。
寄存器方式不合成复位或加载脉冲，不自动驱动扫描控制，不解析外部的模式表达式。使能脉冲不是时钟输出。

### 外部控制采样

`external_sel`、`external_scan`、`external_ratio` 是由测试平台提供采样值的键，
不是 HDL 路径、表达式或寄存器名。测试平台先驱动或观测实际信号，再把值写入树的采样表：

```systemverilog
clk_tree_apply_config(tree);
tree.clear_external_controls();
tree.set_external_control("scan", 0);
tree.set_external_control("route_code", observed_route_code);
tree.set_external_control("div_code", observed_div_code);
tree.build(); // 首次构建；后续更新采样表后使用 tree.configure()
```

- `mux` 和 `inv_mux` 的 `external_sel` 是现有 `source` 的数字键，稀疏键不重新编号。组合控制用其最终选择值。扫描覆盖同时配置 `external_scan` 与 `scan_sel`。
- `clk_mux_3to3.external_sel` 和 `scan_sel` 是同一种六位打包值。省略 `external_scan` 时，原有仅用 `scan_sel` 描述固定扫描场景的方式仍有效。
- `eth_div.external_ratio` 是六位原始编码；例如 19 表示除以 20。扫描为 1 时旁路。原有固定 `scan_mode` 与 `external_scan` 互斥。
- 外部普通选择或分频与同一节点的固定值、RAL 编程互斥；扫描覆盖可以叠加到固定、外部或 RAL 模式。扫描激活时无需普通外部值，不编程被覆盖的寄存器字段。
- `build()`、`configure()` 都在求解前读取采样表，不驱动 DUT。缺失、X/Z、越界或选中不存在的输入均报错。采样值保留至覆盖或清空；模式变更后重新采样，并在本次配置和检查完成前保持对应信号稳定。

### clk_div_with_clken

```yaml
nodes:
  bus_div:
    kind: clk_div_with_clken
    source: osc
    in_path: dut.bus_div_i
    out_paths:
      clk_arm_core: dut.clk_arm_core
      hclk: dut.hclk
      hclken: dut.hclken
    regs:
      div: clk_ctrl.divider[3:0]
      rst: clk_ctrl.reset
      load: clk_ctrl.load

configurations:
  "":
    bus_div: {ratio: 3}
```

默认使用三个具名输出；下游用对应名字引用。clk_arm_core 直通输入，hclk 和 hclken 共用分频。div 绑定四位字段，rst 和 load 可省略；仅有分频字段时也可使用 reg。全局 `settings.plugin.clk_div_with_clken` 支持 `reg_high_means_reset` 和 `settle_ns`，默认分别为 false 和 200。

| 编码 | 分频比 |
| --- | --- |
| `000x` | 2 |
| `001x` | 3 |
| `01xx` | 4 |
| `1xxx` | 6 |
