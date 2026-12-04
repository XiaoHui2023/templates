# DW USB Agent 结构与 SV 配置

## 配置层

`models.py` 的 `class_prefix` 只控制 SystemVerilog 名称，默认 `dw_usb_`。以下类型名使用默认前缀。

| 接入项 | 类型 | 何时设置 |
| --- | --- | --- |
| `agent.settings.vif` | `virtual dw_usb_interface` | 父组件进入 Agent 子组件构建前。绑定测试平台的低有效复位和高有效中断。 |
| `agent.settings.reg_bus` | `dw_usb_reg_bus` | 同一构建阶段。寄存器操作使用这个适配器，适配器实现 32 位读写并返回状态。 |
| `cfg` | `dw_usb_controller_types::config_t` | 每次调用 `configure`、`host_init`、`device_init` 或 `host_setup_smoke` 时传值。 |
| `transfer` / `setup_transfer` | `dw_usb_controller_types::dma_transfer_t` | 传输提交前，按角色与端点准备缓冲区并填写。 |

`controller_types` 是类型容器。配置对象由调用者持有，`cfg = '0` 后可以逐项赋值。

### 控制器配置 config_t

| 字段 | 类型 | 清零值 | 用途 |
| --- | --- | --- | --- |
| `role` | `role_e` | `DEVICE` | 模式必须与当前控制器角色一致。Host/Device Flow 分别校验角色。 |
| `device_speed` | `speed_e` | `HIGH_SPEED` | 通过 DCFG.DEVSPD 请求的 Device 速度，可选 HS、FS、LS。实际识别速度读 DSTS.ENUMSPD。 |
| `enable_hnp` | `bit` | 0 | 配置 HNP 能力位，硬件必须支持。 |
| `enable_srp` | `bit` | 0 | 配置 SRP 能力位，硬件必须支持。 |
| `sof_irq` | `bit` | 0 | 打开 SOF 中断。 |
| `set_tx_levels` | `bit` | 0 | 置 1 时写入下面两个阈值。 |
| `periodic_tx_level` | `tx_empty_level_e` | `HALF_EMPTY` | 周期 TX 阈值，可选 `HALF_EMPTY` 或 `EMPTY`。 |
| `nonperiodic_tx_level` | `tx_empty_level_e` | `HALF_EMPTY` | 非周期 TX 阈值，可选 `HALF_EMPTY` 或 `EMPTY`。 |
| `set_turnaround` | `bit` | 0 | 置 1 时写 USB 周转时间。 |
| `turnaround_code` | `bit [3:0]` | 0 | 由目标 PHY/SoC 提供的寄存器编码。 |
| `frame_interval_code` | `bit [1:0]` | 0 | Device 周期帧结束时点，编码 0/1/2/3 对应 80%/85%/90%/95%。 |
| `host_fs_ls_only` | `bit` | 0 | 置 1 时限制 Host 为 FS/LS。 |
| `fs_ls_clock_code` | `bit [1:0]` | 0 | Host 时钟选择，0 为 30/60 MHz，1 为 48 MHz，2 为 6 MHz。端口复位任务另收实际时钟 Hz。 |
| `rx_fifo_words` | `bit [15:0]` | 0 | RX FIFO 深度，单位为 32 位字。 |
| `nonperiodic_tx_words` | `bit [15:0]` | 0 | 非周期 TX FIFO 深度，单位为 32 位字。 |
| `host_periodic_tx_words` | `bit [15:0]` | 0 | Host 周期 TX FIFO 深度，单位为 32 位字。 |
| `device_in_fifo_words` | `bit [15:0][15:0]` | 全 0 | Device 专用 TX FIFO 的深度，按 FIFO 编号索引。槽 0 由非周期 TX 区负责。 |

当所有 FIFO 深度为 0 时使用硬件现有布局。自定义布局由控制器一次校验容量并安排连续起始地址。

### 单笔传输 dma_transfer_t

| 字段 | 类型 | 用途 |
| --- | --- | --- |
| `channel` | `bit [3:0]` | Host 通道编号。 |
| `endpoint` | `bit [3:0]` | USB 端点编号。 |
| `device_addr` | `bit [6:0]` | Host 访问的 Device 地址。 |
| `direction` | `direction_e` | `OUT` 或 `IN`，以 Host 为参照。 |
| `transfer_type` | `transfer_type_e` | 该模板的 DMA 操作支持 `CONTROL`、`BULK`。枚举还定义 `INTERRUPT`、`ISOCHRONOUS`。 |
| `pid` | `pid_e` | Host 的 `DATA0`、`DATA1`、`SETUP`。Device 用 `SETUP` 选择 EP0 OUT 接收，其他数据切换由端点跟踪。 |
| `max_packet_bytes` | `bit [10:0]` | 端点最大包长，按速率和类型校验。 |
| `tx_fifo` | `bit [3:0]` | Device IN 的 FIFO 编号，EP0 使用 0。Host 和 Device OUT 传 0。 |
| `length_bytes` | `int unsigned` | 请求字节数。 |
| `dma_bus_addr` | `bit [31:0]` | 控制器总线侧的字节地址，按四字节对齐。 |
| `capacity_bytes` | `int unsigned` | 实际可用空间，包含控制器写入的整包余量。 |

## Sequence 和公开任务

| 层 | `agent.sqr` 直接任务 | 职责 |
| --- | --- | --- |
| Operation | `check_status(status, expected_reset_n, expected_intr)` | 采样复位和中断，并返回比对结果。 |
| Operation | `configure(cfg, status)`、`reset_host_port(phy_clock_hz, status)` | 控制器设置、Host 端口复位。 |
| Operation | `set_device_connected(connected, status)`、`configure_ep0(fs_max_packet_bytes, status)`、`set_device_address(device_addr, status)` | Device 连接、EP0 和地址设置。 |
| Operation | `start_dma(transfer, status)`、`finish_dma(dma_irq_status, transferred_bytes, status)` | 启动和收集分别暴露，测试平台可以在两步之间安排 VIP。 |
| Operation | `wait_device_events(irq_mask, poll_limit, irq_status, status)`、`acknowledge(global_irq_mask, otg_irq_mask, port_change_mask, status)`、`after_reset(status)` | 按次数轮询全局事件、确认事件，以及硬件复位后的软件状态清理。 |
| Flow | `host_init(cfg, phy_clock_hz, status)` | 执行配置和根端口复位。 |
| Flow | `device_init(cfg, status)` | 执行配置和软连接。速度识别及 EP0 操作由上层安排。 |
| Flow | `dma_transfer(transfer, dma_irq_status, transferred_bytes, status)` | 执行启动和收集。调用前安排另一个 USB 设备或主机的配合动作。 |
| Test | `host_setup_smoke(cfg, phy_clock_hz, setup_transfer, dma_irq_status, transferred_bytes, passed, status)` | 调用 Host 和 DMA Flow，检查控制 SETUP 完成且字节数等于 8。 |

每个任务创建并填充请求，启动对应 Sequence，转出应答。寄存器和信号访问位于 Operation。Flow 以当前 Sequence 作为父级启动子 Sequence，在失败处返回原状态。Test 负责场景判定。原先通过 `sqr.controller` 的调用可改为调用 `sqr` 同名 task，`after_reset` 现在有一个状态输出。

## 名称与寄存器字段

| 公开名称 | 寄存器或对象 | 值的含义 |
| --- | --- | --- |
| `device_speed` | DCFG.DEVSPD | 请求速度。实际状态由 DSTS.ENUMSPD 表示。 |
| `turnaround_code` | GUSBCFG.USBTRDTIM，STM32 手册称 TRDT | 传入适配目标核的四位编码。用 `set_turnaround` 指定是否写该字段。 |
| `frame_interval_code` | DCFG.PERFRINT，STM32 手册称 PFIVL | 传入周期帧结束时点的编码。 |
| `fs_ls_clock_code` | HCFG.FSLSPCLKSEL | 传入时钟选择编码。根端口操作另需用 Hz 表示的 `phy_clock_hz`。 |
| 各 FIFO 的 `*_words` | GRXFSIZ、GNPTXFSIZ、HPTXFSIZ、DPTXFSIZn | 深度以 32 位字计，专用 IN FIFO 数组按 FIFO 编号索引。 |
| `poll_limit` | Device 事件轮询 | 轮询次数上限。每次轮询本身的总线耗时另计。 |
| `irq_status` / `dma_irq_status` | GINTSTS / HCINTn、DIEPINTn 或 DOEPINTn | 返回原始寄存器状态，`status` 另返回 UVM 执行状态。 |

调用时以表中的类型与具名实参为准。常用缩写中，`cfg` 表示配置，`IRQ` 表示中断，`FS/LS` 表示全速和低速。FIFO 深度按字填写，传输长度和缓冲区容量按字节填写。

## 命名审核

先在调用点验证对象、单位、状态和参数方向读得清楚，再选语义完整的候选中最短的一项。作用域已给出控制器与 DMA 等上下文，字段可省去重复词。审核记录在 `sequence.contract.json` 的 `naming_review`，生成门禁检查审核覆盖、候选取舍，以及表格、公开签名和生成源码的一致性。

## 扩展顺序

1. 有新的寄存器动作时，在 `core` 的责任文件实现一次，公开给一个 Operation。该目录放置请求、应答和行为文件。
2. 多个已有动作需要按顺序复用时，新增 Flow。只想更换参数时，复用已有请求。
3. 一次运行需要得出明确结论时，新增 Test Sequence。断言检查应答或独立观察值，并保留底层错误状态。
4. 将新入口接入 kit，并更新 `all.f.j2` 与 `sequence.contract.json`。文件清单按基础类型、请求与应答、Operation、Flow、Test、kit、Agent 的依赖顺序排列。

`python tools/check_dw_usb_sequence_layers.py` 使用正常生成入口检查两种前缀，并验证拒绝绕过与错误依赖的反例。模板仓库源提交验证器在该族相关改动时执行同一检查，提交阶段读取 Git 暂存区中的模板。
