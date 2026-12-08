# DW USB Agent 结构与配置

调用链为 Sequencer → Sequence → Controller → RAL 前门。Operation 调一次 controller，Flow 串联子 Sequence 和传播失败，Test 检查场景结果。Sequencer 透传 typed `req` 与 `rsp`。

## Python 生成配置

| 配置 | 默认值 | 用途 |
| --- | --- | --- |
| `class_prefix` | `dw_usb_` | SV 类型名前缀 |
| `reset_us` | 50 | 根端口复位保持，µs |
| `recovery_us` | 10 | 释放复位后的恢复，µs |
| `poll_limit` | 1000 | 每次状态等待的最多读次数 |
| `poll_us` | 1 | 轮询间隔，µs |
| `max_transfer_bytes` | 65535 | 单次 DMA 的软件字节上限 |
| `fs_ep0_packet_bytes` | 64 | FS EP0 包长，可用 8、16、32、64 字节 |

## SV settings

六个运行参数由同名模板默认值初始化，环境可在执行 Sequence 前赋值。

| 字段 | 用途 |
| --- | --- |
| `regmodel`、`map` | 已锁定的 DWC2 RAL block 与所属的字节寻址 map |
| `id_mask`、`expected_id` | 对实际读值 `actual_id` 应用掩码后与期望值比较 |
| `cfg` | 角色、Device 速度、PHY 转向周期、Host FS/LS 时钟选择、HNP/SRP、SOF、发送阈值和 FIFO 布局 |
| `phy_clock_hz` | Host 实际 PHY 时钟频率，Hz |
| `dma_memory`、`dma_map`、`dma_memory_base` | 用于数据检查的 8 位 UVM 内存模型、前门 map 和 DMA 总线侧起始地址 |

| `cfg` 字段 | 用途 |
| --- | --- |
| `role`、`device_speed` | 目标当前角色，以及 Device 的请求速率 |
| `enable_hnp`、`enable_srp`、`sof_irq` | OTG 能力位和 SOF 中断 |
| `set_tx_levels`、`periodic_tx_level`、`nonperiodic_tx_level` | 发送 FIFO 中断阈值与写入使能 |
| `set_turnaround`、`turnaround_code` | GUSBCFG USBTRDTIM 的写入使能与编码 |
| `frame_interval_code` | Device DCFG PERFRINT 编码 |
| `host_fs_ls_only`、`fs_ls_clock_code` | Host 的 FS/LS 限制与 PHY 时钟编码 |
| `rx_fifo_words`、`nonperiodic_tx_words`、`host_periodic_tx_words`、`device_in_fifo_words` | 动态 FIFO 分区，深度单位为 32 位字 |

`cfg` 的 FIFO 容量以 32 位字计，深度全部为零时沿用硬件布局。控制器在操作前检查硬件公布的 DMA 架构、FIFO、通道数和端点能力。请求的 `endpoint_addr` 包含方向位，`max_packet_bytes` 是端点 MPS，`length_bytes` 是本次请求长度。`capacity_bytes` 是已分配容量，`dma_bus_addr` 是控制器可访的 DMA 地址。响应中的 `status` 用于传播失败。

## Sequencer 入口

| 层级 | 入口 | 行为 |
| --- | --- | --- |
| Operation | `check_core_id(rsp)` | 读取并比较 Core ID |
| Operation | `configure(rsp)` | 配置当前角色 |
| Operation | `reset_host_port()` | 上电、等待连接、复位、确认使能，失败报告 UVM error |
| Operation | `device_connect(req, rsp)` | 软连接或断开 |
| Operation | `configure_ep0(rsp)` | 根据枚举速度配置 EP0 |
| Operation | `device_set_address(req, rsp)` | 修改本端 DCFG 地址 |
| Operation | `wait_device_ready(rsp)` | 等待并应答 USB reset 和 enumeration done |
| Operation | `start_dma(req, rsp)` | 启动 Host 通道或 Device 端点 DMA |
| Operation | `finish_dma(rsp)` | 等待完成、获取长度、应答终止事件 |
| Operation | `access_buffer(req, rsp)` | 访问 DMA 缓冲 |
| Flow | `host_init(rsp)` | 检查 ID、配置、复位 |
| Flow | `device_init(rsp)` | 检查 ID、配置、软连接、等事件、配置 EP0 |
| Flow | `transfer(req, rsp)` | 启动与完成一笔 DMA |
| Flow | `host_set_address(req, rsp)` | 在地址 0 执行 SETUP OUT 和 DATA1 IN 状态阶段 |
| Test | `host_setup_smoke(req, rsp)` | 主机初始化和地址分配 |
| Test | `host_bulk_dma(req, rsp)` | 校验 Host Bulk IN 接收数据 |
| Test | `device_enum_dma(req, rsp)` | 初始化 Device 后校验 Bulk OUT 接收数据 |
| Test | `run_test(name, req, status)` | 用例名分发并检查请求类型 |

同一 Agent 的管理操作和传输在测试环境中串行执行。DMA 超时或启动结果未知时，先完成未决传输或复位环境再复用通道及缓冲。
