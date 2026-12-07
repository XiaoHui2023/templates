# DW USB Agent 结构与配置

`models.py` 的 `class_prefix` 只配置生成的 SV 类名前缀，默认 `dw_usb_`。父组件在 Agent 的构建阶段前设置 `agent.settings.vif` 和需要寄存器访问时的 `agent.settings.regmodel`。寄存器模型类型为 `uvm_reg_block`，接收环境已有模型。

| 层 | `agent.sqr` 任务 | 用途 |
| --- | --- | --- |
| Operation | `check_status(status, expected_reset_n, expected_intr)` | 检查测试平台信号。 |
| Operation | `check_core_id(id_reg, map, id_mask, expected_id, actual_id, status)` | 通过指定的 RAL map 读 Core ID 并做掩码比较。 |
| Operation | `reset_host_port(reset_us, recovery_us, status)` | 按调用者提供的时间执行复位骨架。 |
| Operation | `transfer(endpoint_addr, max_packet_bytes, length_bytes, status)` | 将端点地址、最大包长和请求长度交给目标 Sequence。 |
| Flow | `host_init(id_reg, map, id_mask, expected_id, reset_us, recovery_us, actual_id, status)` | Core ID 检查成功后调用端口复位 Sequence。 |

`id_mask` 必须非零，`reset_us` 必须非零，`recovery_us` 可为零。两个参数均为整数微秒。

端点地址包含方向位。最大包长和请求长度均以字节计。最大包长取自目标端点配置，应符合实际速度和传输类型对应的 USB 规范。初版自带的 DMA、FIFO 和中断编程接口已移除，目标环境通过扩展 Operation 接入。
