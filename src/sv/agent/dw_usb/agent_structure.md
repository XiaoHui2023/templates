# DW USB Agent 结构与配置

`models.py` 的 `class_prefix` 只配置生成的 SV 类名前缀，默认 `dw_usb_`。需要寄存器访问时，父组件在 Agent 构建前传入 `agent.settings.regmodel`。寄存器模型类型为 `uvm_reg_block`，接收环境已有模型。

| 层 | `agent.sqr` 任务 | 用途 |
| --- | --- | --- |
| Operation | `check_core_id(id_reg, map, id_mask, expected_id, actual_id, status)` | 通过指定的 RAL map 读 Core ID 并做掩码比较。 |
| Operation | `reset_host_port(reset_us, recovery_us, status)` | 按调用者提供的时间执行复位骨架。 |
| Operation | `transfer(endpoint_addr, max_packet_bytes, length_bytes, status)` | 将端点地址、最大包长和请求长度交给目标 Sequence。 |
| Flow | `host_init(id_reg, map, id_mask, expected_id, reset_us, recovery_us, actual_id, status)` | Core ID 检查成功后调用端口复位 Sequence。 |

`id_mask` 必须非零，`reset_us` 和 `recovery_us` 均为整数微秒。默认要求 USB 2.0 根端口复位至少 50,000 微秒、恢复至少 10,000 微秒。专用加速仿真可以显式设置 `agent.settings.allow_short_reset = 1` 后传入 `50, 10`。该时序只用于加速用例。复位保持时间始终大于零。

端点地址包含方向位。最大包长和请求长度均以字节计。最大包长取自目标端点配置，应符合实际速度和传输类型对应的 USB 规范。初版自带的 DMA、FIFO 和中断编程接口已移除，目标环境通过扩展 Operation 接入。
