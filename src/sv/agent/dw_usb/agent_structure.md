# DW USB Agent 结构与配置

`models.py` 的 `class_prefix` 配置生成的 SV 类名前缀，默认 `dw_usb_`。需要寄存器访问时，父组件在 Agent 构建前传入 `agent.settings.regmodel`。寄存器模型类型为 `uvm_reg_block`，接收环境已有模型。

| 层 | `agent.sqr` 任务 | 用途 |
| --- | --- | --- |
| Operation | `check_core_id(id_reg, map, id_mask, expected_id, actual_id, status)` | 通过指定的 RAL map 读 Core ID 并做掩码比较。 |
| Operation | `reset_host_port()` | 使用模板时序执行端口复位。失败通过 UVM 报告。 |
| Operation | `transfer(endpoint_addr, max_packet_bytes, length_bytes, status)` | 将端点地址、最大包长和请求长度交给目标 Sequence。 |
| Flow | `host_init(id_reg, map, id_mask, expected_id, actual_id, status)` | Core ID 检查成功后调用端口复位 Sequence。 |

`id_mask` 必须非零。模板 YAML 的 `reset_us` 和 `recovery_us` 默认分别为 50 和 10，单位为微秒，用于快速仿真。两项初始化到 `agent.settings`，环境可在执行前覆盖实例值。`reset_host_port()` 和 `host_init` 从同一 settings 取值。标准时序用例设置至少 50,000 和 10,000 微秒。

端点地址包含方向位。最大包长和请求长度均以字节计。最大包长取自目标端点配置，应符合实际速度和传输类型对应的 USB 规范。初版自带的 DMA、FIFO 和中断编程接口已移除，目标环境通过扩展 Operation 接入。

| 归属 | 当前内容 |
| --- | --- |
| 生成配置 | `class_prefix` 控制 SV 类型名，`reset_us` 和 `recovery_us` 提供实例初值。 |
| SV 实例设置 | `regmodel` 由环境绑定，复位时序可按实例覆盖。 |
| 寄存器检查入参 | `check_core_id` 和 `host_init` 明确接收本次使用的寄存器、map、掩码和期望值。 |
| 传输入参 | `transfer` 接收本次端点地址、端点包长和请求长度。 |
| 运行结果 | ID 检查返回读回值与状态，传输返回状态。独立复位失败由 UVM 报告，`host_init` 保留流程状态。 |

## 使用示范

默认时序下直接调用 `agent.sqr.reset_host_port()`。同一份生成代码可供多个 Agent 使用，各实例可在复位前设置自己的时间。

```systemverilog
agent.settings.reset_us = 100;
agent.settings.recovery_us = 20;
agent.sqr.reset_host_port();
```

## 旧复位接口迁移

| 旧代码位置 | 改动 |
| --- | --- |
| settings 的 `allow_short_reset`，Operation 的 `MIN_ROOT_RESET_US` 和 `MIN_RESET_RECOVERY_US` | 删除开关与分支，实例 settings 持有要执行的时间。 |
| `reset_host_port` 和 `host_init` 的两个时序参数及请求字段 | 删除逐层透传。Flow 仍调用同一个复位 Operation。 |
| `reset_host_port_req` 及 filelist 条目 | 删除空请求类。复位 Operation 保留内部应答供 Flow 判断。 |
| 独立复位原有 `status` 输出 | 改为直接报告 UVM 错误。目标工程的 `set_port_reset(asserted, status)` 继续把访问结果交给 Operation。 |
