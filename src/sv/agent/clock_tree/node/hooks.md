# 节点钩子

通用代码通过 node_base 调用虚方法。没有实现的可选能力使用默认行为；插件只重载自己需要的部分。

## Python 属性

| 方法 | 输入与结果 |
| --- | --- |
| `configuration_type(values)` | 同名插件在内部选择配置模型；不会更改节点的 `kind` |
| `sv_type_parameters` | 同名 SV 插件的内部类型参数；不替换插件名 |
| `binding_assignments(registers)` | 校验当前输出组的寄存器，返回额外SV成员赋值 |
| `sv_assignments()` | 返回显式属性对应的SV成员赋值 |
| `output_ports` | 插件声明内部通道及顺序；无明确名字的多路端口使用数字字符串。节点不得定义输出组 |
| `validate_node(node, input_keys)` | 只校验当前节点和实际保留的输入键，不修改拓扑 |
| `port_paths_for_output(output, ports)` | 为当前输出组分配输入、输出和测量端口 |
| `owns_register_bindings(output)` | 默认每组各自绑定；接收插件内部通道键，单一物理控制者只为自己的通道生成绑定 |
| `register_role(role, access)` | 返回字段的 `RegisterRole`；每个实际生成绑定的角色都必须声明 |

新增节点时把同名 Python 插件登记到 `PLUGIN_CONFIGS`，并把同名 SV 文件加入两个文件清单。新增全局设置时继承 NodePluginSettings，向 `PLUGIN_SETTINGS` 登记作用域。模板通过 `plugin_value` 读取回退值；十进制容差用 `plugin_fraction` 转成整数分子、分母。

框架校验节点的引用和环路，再绑定寄存器。

### 寄存器角色

| 角色类型 | 插件声明 |
| --- | --- |
| `steady` | 最终写入字段的 SV 编码表达式。只有部分场景写入时，再声明非随机的写入条件 `when` |
| `status` | 只读状态，例如 PLL 的 `lock` |
| `trigger` | 单独触发动作，例如分频器的 `load` |
| `sequence` | 由多步编程处理的字段，例如分频器复位和 PLL 编程字段 |

后面三类可在插件的 `register_role_modes` 中声明，不生成稳态等式。未声明的角色返回 `None`，即使只绑定一次，生成也报 `UNDECLARED_REG_ROLE`。共享同一切片的声明类型不一致时报 `REG_ROLE_CONFLICT`。

稳态角色还必须声明执行策略：

| 策略 | 同一字段有多个写入者时 |
| --- | --- |
| `merge` | 合并组和编码一致时合并最终写入；SV 钩子返回的字段和值必须与声明一致 |
| `ordered` | 只允许彼此无上下游依赖、编码一致的配置动作分别执行；各自的复位、触发等字段另行校验 |
| `owner` | 当前场景只允许一个物理控制者；包含编程序列或需要独立切换时使用 |

只读状态使用 `read`；复位、触发和多步编程默认按 `owner` 声明。写入策略由插件定义，不从 YAML 读取，也不按 `kind` 推断。

`merge_group` 按执行契约区分同值也不能混用的写入者，不用插件名作为组名。使用 `observe_shared_write()` 省略无变化写入的插件用 `stable_readback` 组：组内节点的临时需求不会改写该字段。不要与会临时改写字段的控制混组。

多输出插件只有在同一个输出实际执行公共字段写入时，才把这些角色列入 `internal_shared_writer_roles`；其余输出仍有独立的写入归属。不能用节点名相同来推断共用一个控制者。

稳态编码应直接使用随机成员与整数运算。写入条件只能引用随机化前已采样的非随机成员，不使用函数。例如 MUX 用 `!sampled_scan` 表示当前模式使用选择寄存器。只有兼容的共享写入者参与同一稳态等式；进入扫描旁路的节点不声明本次写入。

同一物理器件的多个输出仍由插件关联配置 owner；它们不因绑定路径一致就变成多个独立写入者。生成的等式不合并写动作，也不替代 PLL 或其他多步编程的所有权校验。

## 连接与初始化

| 方法 | 默认行为或用途 |
| --- | --- |
| `set_source(key, parent)`、`get_source(key)` | 空键使用source，其他键使用sources数组 |
| `set_output_peer(key, peer)` | 保存同器件输出对象 |
| `collect_source_nodes(nodes)` | 收集上游节点 |
| `collect_input_keys_from_source(parent, keys)` | 找出连接某上游的输入键 |
| `post_register_bind()` | 绑定完成后的初始化，默认无操作 |
| `interfaces_connected()` | 所有接口分配后的初始化，默认无操作 |
| `get_in_vif(key)`、`get_out_vif(key)` | 返回指定端口的virtual interface |

接口声明及相关方法放在接口保护宏内。纯配置编译时不能引用未编译的 interface。

## 配置

| 方法 | 默认行为或用途 |
| --- | --- |
| `has_configuration()` | 默认false，不添加最终配置动作 |
| `requires_observed_descendant()` | 默认false；可要求存在有效下游测量节点 |
| `configuration_owner()` | 默认自身；多输出可返回共同控制者 |
| `availability_key()` | 默认节点实例ID；等价控制可共用key |
| `configuration_signature()` | 最终编码签名，默认空 |
| `shared_configuration_write(value)` | 默认返回 null；能合并的最终单字段写入返回绑定切片和编码 |
| `shared_write_supplies_input()` | 默认 false；声明直接上游可由同一次写入开启，不必在写前已开启 |
| `shared_configuration_completed()` | 共享写入成功后提交本节点状态；默认无操作 |
| `configuration_preserves_availability()` | 默认true，最终状态仍可供使用 |
| `observe_configuration(context)` | 读取规划所需状态，默认无操作 |
| `plan_configuration(context, target)` | 增加最终动作依赖，默认无操作 |
| `plan_requirement(context, lease)` | 默认请求上游运行到自身release |
| `acquire_requirement(context, lease)` | 建立临时状态，默认无操作 |
| `release_requirement(context, lease)` | 恢复临时状态，默认无操作 |
| `execute_configuration(context, token)` | 默认 token 0 执行写入，不等待就绪 |
| `apply_configuration(cfg, configured)` | 只做寄存器访问，默认不写；上层代码负责准备输入时钟 |
| `await_configuration(cfg)` | 可供直接调用的独立就绪等待；配置计划不调用 |
| `poll_configuration(context, token, complete, retry_ns)` | 分次检查完成；未实现时拒绝调用 |
| `clock_rate_hz()` | 根据实际编码计算频率，默认沿source读取 |
| `default_output_activity(upstream)` | 返回输出活动预期，或指定继承预期的输入；默认 `auto` |
| `collect_control_regs(regs)` | 返回已登记控制切片 |
| `apply_low_power_preference()` | 默认不改变状态 |

共享key的多个最终目标要有相同且非空的编码签名。临时供钟放在lease，不修改 `_resolved_*`。完整机制见 [配置计划](base/config/README.md)。

只为无额外编程步骤、可以重复写同一编码的最终字段实现共享写入钩子。共享路径不再执行本节点的 `apply_configuration()`；节点状态由完成钩子更新。需要复位、触发或自定义写入顺序的实现仍用自己的配置动作，不使用此钩子。

配置顺序由动作依赖决定，不由 `kind` 或输入文件顺序决定。消费者在 `plan_configuration()` 请求上游可用；提供者在 `plan_requirement()` 声明怎样满足请求。用 `after_action(后做的动作, 先做的动作)` 登记先后关系。例如分频器的 `require_source()` 会把其写入动作放在上游可用之后；若上游是可编程 PLL，PLL 写入后还需由 `poll_configuration()` 读到锁定，才能放行该下游。没有依赖的动作无需等待；动作依赖有环时不会执行配置动作。

## 配置回归

从仓库根运行以下命令。将 `JINJA_BUILD_EXECUTABLE` 指向生成器，`CLOCK_TREE_UVM_SRC` 指向包含 `uvm_pkg.sv` 的目录；安装 pyslang 检查 SystemVerilog 展开。每次生成探针时使用尚不存在的 `CLOCK_TREE_PROBE_OUTPUT` 目录。最后一步在安装了 Verilator 的 Linux 环境执行。

```bash
export JINJA_BUILD_EXECUTABLE=/path/to/jinja-build
export CLOCK_TREE_UVM_SRC=/path/to/uvm/src
export CLOCK_TREE_PROBE_OUTPUT=.agent-tmp/clock-tree-register-fixture
python tools/check_clock_tree_generation.py &&
    bash tools/run_clock_tree_register_probe.sh "$CLOCK_TREE_PROBE_OUTPUT" "$CLOCK_TREE_UVM_SRC" .agent-tmp/clock-tree-register-build
```

该测试使用生成的时钟树连接和配置调度器，直接提供已求解的目标值，用替身寄存器服务检查路由、编码、PLL 锁定前后顺序及重复写入。它不验收整树随机求解或真实 RAL 总线。

## 测量

| 方法 | 默认行为或用途 |
| --- | --- |
| `is_observable()` | vif已连接时为true |
| `supports_duty_observation()` | 默认false，普通测量不检查占空比 |
| `duty_waveform_supported()` | 透明输出继承所选输入；器件插件声明自身输出是否适合普通占空比测量 |
| `output_duty_check_enabled(key)` | 默认true，功能输出检查占空比 |
| `output_frequency_window(key)` | 自身输出的平均周期数，默认1 |
| `measurement_frequency_window(key)` | 合并自身与前级的平均窗口 |
| `output_max_rise_gap_ns(expected, input_hz, key)` | 最大上升沿间隔，单位ns；input_hz为0时使用树中配置 |

普通测量沿连接计算窗口；flip 使用独立输入，只采用节点自身窗口。量化输出应提供实际激励频率。增大平均窗口不改变最终允许误差。

## 功能检查

`run_functional_contract` 是公共执行入口，插件不重载它。它保存实际控制切片，调用插件检查，恢复配置，最后释放驱动。

| 方法 | 插件职责 |
| --- | --- |
| `has_functional_contract()` | 默认false；声明是否提供功能检查 |
| `exercise_functional_contract(api, did_check, did_skip, failures)` | 驱动输入、操作寄存器、检查输出；返回时保留驱动 |
| `restore_configuration(cfg, saved)` | 默认恢复控制切片；延迟提交器件要补load、复位或等待 |
| `is_stability_anchor()` | 默认false；stable节点作为保护起点 |
| `preserves_native_input()` | 默认false；时钟源可声明保留原生输入 |

插件用 `prepare_functional_clock(api, upstream, key, stimulus_hz, input_hz)` 准备输入。受保护的输入只测量，其他输入可驱动；返回的频率用于计算输出期望。公共入口只释放本次启动的驱动。

`did_check` 与 `did_skip` 必须恰有一个为true。缺接口或输入准备失败时，在写寄存器前返回skip。写过寄存器后返回did_check，公共入口恢复控制切片。仿真终止或总线致命错误不保证恢复。

插件通过 `check_output(api, vif, label, expected, passed, key, input_hz)` 检查输出；key与input_hz可省略。测量和寄存器访问使用传入服务，不在公共sequence里添加器件类型判断。
