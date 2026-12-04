# DW USB 2.0 控制器接入

## 模式

| 选择 | 取值 | 对本模板的影响 |
| --- | --- | --- |
| 控制器角色 | Host、Device、DRD/OTG | Host 发起事务，Device 以端点应答。DRD 表示能够切换角色。OTG 的 SRP 用于发起会话，HNP 用于协商主机角色。配置检查当前硬件角色和 SRP/HNP 能力；ID/VBUS 与角色切换由测试平台处理。 |
| USB 2.0 线速 | LS 1.5 Mb/s、FS 12 Mb/s、HS 480 Mb/s | LS 支持 Control/Interrupt，FS 和 HS 支持四类传输。FS 和 LS 按 1 ms 帧，HS 按 125 µs 微帧。能否使用 LS Device 和 HS 由 PHY 与核配置决定。 |
| 端点传输类型 | Control、Bulk、Interrupt、Isochronous | Control 含 SETUP、可选 DATA 与反向 STATUS。Bulk 适合可靠数据。Interrupt 是主机周期调度。Isochronous 适合有时限的数据，协议不对数据错误重传。当前入口实现直连 Control/Bulk。 |
| 数据搬运方式 | Slave/PIO、外部 DMA、内部 Buffer DMA、Descriptor DMA | 当前入口使用内部 Buffer DMA 与单个可寻址缓冲区。AXI/AHB 内存准备、缓存一致性及数据比对由测试平台负责。 |
| PHY 接口 | UTMI+ 8/16 位、ULPI、独立 FS PHY | PHY 接法、宽度、时钟、复位及 VBUS 由目标平台配置。模板可显式设置 PHY 周转值。 |

[USB 2.0 Specification](https://www.usb.org/document-library/usb-20-specification) · [USB-IF OTG](https://www.usb.org/usb-on-the-go) · [Synopsys USB 2.0 HS OTG Controller](https://www.synopsys.com/designware-ip/interface-ip/usb/usb-2-0-hs-otg.html)

## 接口和调用

先加载 UVM 包及宏，在同一编译单元按生成的 `all.f` 加载文件。实例化 `dw_usb_interface` 并把句柄绑定到 `agent.settings.vif`。实现 `dw_usb_reg_bus.read32/write32`，通过实际总线或外部 RAL 前门访问 32 位寄存器。偏移从 IP 基址起算，读写失败用 `uvm_status_e` 返回。父组件在 agent 构建前将适配器赋给 `agent.settings.reg_bus`。只使用原有 `agent.sqr.check_status()` 时可以省略适配器。

用 `agent.sqr` 调用以下任务。一个 TB 进程负责串行调用，同一时刻由一个 TB 进程管理寄存器写入及 W1C 状态。角色、PHY、板级时钟、核心复位及端口电源路径先由测试平台准备。控制器配置阶段要求 IP 空闲。Sequence 结构、全部 SV 字段和任务签名见 [Agent 结构与 SV 配置](agent_structure.md)。测试平台确实复位硬件后调用 `after_reset(status)` 清掉旧的软件传输状态。

- **配置**。构造 `dw_usb_controller_types::config_t` 并设置角色。Device 默认速度枚举值为 HS，独立 FS PHY 应显式选 `FULL_SPEED`。如果沿用上电 FIFO 划分，所有 FIFO 深度配置留 0。自定义布局按 RX、非周期 TX、Host 周期 TX 或 Device 专用 IN FIFO 的顺序从零地址连续分配。使用 `device_in_fifo_words[1..N]` 为硬件的每个专用 FIFO 提供深度，槽 0 由非周期 TX 区负责。核报告的 FIFO 容量是上限。选深度时还需考虑最大包、并发端点、突发和 DMA 保留项。
- **Host 端口**。调用 `reset_host_port(phy_clock_hz, status)`，使用连接状态位等待设备，复位保持 50 ms，端口使能后更新 HFIR，最后留 10 ms 恢复时间。根端口复位和恢复时间见 USB 2.0 §7.1.7.5。50 µs、HFIR=14000 或 30000 都应作为具体 bench 配置逐项复核。例如 30 MHz 得到 HS 3749 和 FS 29999。
- **Device 端口**。调用 `set_device_connected(1, status)` 连接。使用 `wait_device_events()` 收集 USBRST 和 ENUMDONE，通过 `configure_ep0(fs_max_packet_bytes, status)` 按枚举速度设置两个方向的 EP0。在对应事件处理后调用 `acknowledge()`。标准 SET_ADDRESS 的生效时点由发起控制流的 test/VIP 管理。
- **DMA 传输**。用 `dma_transfer_t` 分别描述 Host 通道和目标端点，或 Device 端点和方向。Host 使用 `SETUP`/ `DATA0`/ `DATA1` 选择控制阶段；Device 通过 `SETUP` 标明 EP0 OUT 的 SETUP 接收，常规数据切换由端点硬件跟踪。IN/OUT 始终以 Host 为参照。传输的 DMA 地址为 32 位四字节对齐值，容量是控制器可访问的实际缓冲区大小。Host IN 的非零长度和 Device OUT 的数据长度可能向上取整到包长，EP0 SETUP 要留 24 字节。完成后检查 `status`、实际字节数和载荷内容。
- **中断**。`finish_dma(dma_irq_status, transferred_bytes, status)` 消费对应通道或端点的终结事件。Host 等 CHHLTD，以完成且无错误判成功。Device EP0 OUT SETUP 以 SETUP 位终结，可同时清除观察到的传输完成位。超时或总线错误不会释放在途缓冲区，测试平台应继续收集终结结果，或复位硬件后调用 `after_reset(status)`。轮询默认 1000 次、迭代间隔 1 µs，单次总线访问时长另计。Device 全局事件等待由 `poll_limit` 指定读取次数。若目标核在初始化后仍处于 Global NAK，平台需按其版本完成清除。

## 截图场景与模板操作

| 输入中的行为 | 对应操作 | 寄存器写入或观察 |
| --- | --- | --- |
| 总线与全局中断初始化 | `configure` | `GAHBCFG.HBSTLEN = 1`、`GAHBCFG.DMAEN = 1`，完成各层掩码后写 `GAHBCFG.GLBLINTRMSK = 1`。两个 TX 空阈值按配置填写。 |
| OTG 能力和事件 | `configure`、`acknowledge` | `GUSBCFG.HNPCAP/SRPCAP` 按 `GHWCFG2.OP_MODE` 检查，能力开启时使能 `GINTMSK.OTGINT`。清会话结束及 HNP 检测时写相应的 `GOTGINT` 状态位。 |
| Device 复位和速度识别 | `set_device_connected`、`wait_device_events`、`configure_ep0` | `DCFG.DEVADDR = 0`，`DCFG.DEVSPD` 按速度与 PHY 选择，`GINTMSK` 使能 USBRST、ENUMDONE、ERLYSUSP、USBSUSP 及可选 SOF。EP0 IN/OUT 掩码初始开启，两个 MPS 按 DSTS 解码。 |
| Host 上电和根端口复位 | `reset_host_port` | `HPRT.PRTPWR = 1`，等待 `HPRT.PRTCONNSTS = 1`，拉高再释放 `HPRT.PRTRST`，等 `HPRT.PRTENA = 1`。按实际速度计算 HFIR 并单独确认观察到的端口事件。 |
| HS、FS、LS 和 PHY 参数 | `configure`、`configure_ep0`、`reset_host_port` | `GUSBCFG.PHYIF` 和 PHY 选择由平台写，`USBTRDTIM` 可按明确的周转值覆盖。截图 5/9 作为 bench 值。PHY 时钟不能从一个线速名称反推出唯一值。 |
| RX、非周期 TX、周期或专用 TX FIFO | `configure` | `GRXFSIZ.RXFDEP` 确定第一个 TX 区起点，`GNPTXFSIZ` 之后按角色分配 `HPTXFSIZ` 或 `DPTXFSIZn`。截图的 RX 公式依赖端点/包数，字数按字节除以 4 向上取整，额外状态字及保留区按目标版本的手册确定。 |
| Device EP0 OUT SETUP | `start_dma` 后 `finish_dma` | `DOEPTSIZ0.XFERSIZE = 24`、`DOEPTSIZ0.PKTCNT = 1`、`DOEPTSIZ0.SUPCNT = 3`。依次写长度、`DOEPDMA0` 和 `DOEPCTL0.CNAK/EPENA`。用 `DOEPINT0.SETUP` 判定；同一快照里若有完成位，一并确认。 |
| Device EP0 IN 零长状态 | `start_dma` 后 `finish_dma` | `DIEPTSIZ0.XFERSIZE = 0`、`DIEPTSIZ0.PKTCNT = 1`，写 `DIEPDMA0` 后使能 EP0 IN。 |
| Device EP7 OUT、EP1 IN 批量 | `start_dma` 后 `finish_dma` | 配置对应的 DIEPTSIZn/DOEPTSIZn、DIEPDMAn/DOEPDMAn 和 DIEPCTLn/DOEPCTLn。启用端点前设置方向对应的 DAINTMSK；IN 明确给出 TX FIFO 编号。 |
| Host 通道 0 SETUP、通道 1 Bulk IN | `start_dma` 后 `finish_dma` | SETUP 以 `HCTSIZ0.PID = SETUP` 表示，编码 3、长度 8、包数 1。Bulk IN 根据实际 MPS 计算 HCTSIZ；HCCHAR 填地址、端点、方向和传输类型，HCDMA 写完再置 CHENA。 |
| 确认端口、通道与端点中断 | `acknowledge` 或 `finish_dma` | `GINTSTS.USBRST/ENUMDONE`、`HPRT.PRTENCHNG`、`HCINTn.XFERCOMPL`、`DIEPINTn/DOEPINTn.XFERCOMPL` 分别走自己的状态寄存器。掩码寄存器和汇总中断位不承担清除。 |

## 截图步骤的取舍

- 截图中的 `HNPCapB`、`SRPCapB` 条件会误匹配禁用或保留的 OP_MODE。模板按能力编码逐项检查。HNP/SRP 状态机仍由平台或 VIP 提供。
- `GSNPSID` 签名相符也要按对应版本手册确认寄存器访问类型。Host 通道完成应确认 `HCINTn.XFERCOMPL`。写 `HCINTMSKn.XFERCOMPL` 只改变中断使能。
- `DCFG.PERFRINT` 与 SOF 使能各有用途。FS/LS 不能按 `ENUMSPD >= 2` 一律把 EP0 降到 8 字节。`DSTS.ENUMSPD=3` 表示 FS48。
- 端点号、FIFO 号、通道号是三个独立坐标。图里的 EP7 OUT、EP1 IN 和通道 0/1 可以作为场景选择。HS Bulk 的 MPS 为 512，FS Bulk 才可按端点描述符使用 8/16/32/64。传输 16 字节和 MPS=16 是两个独立参数。
- FIFO 300/256/512、固定周转值 5/9、PHY 宽度、目标地址 0x11 和固定通道掩码都是场景数据。评估时使用硬件能力、实际时钟和枚举结果。目标 RTL、专有 RAL 字段映射与 PHY/VIP 联调需要项目环境。

[USB 规范与电气合规资料](https://www.usb.org/document-library/usb-20-specification) · [Linux DWC2 Host](https://raw.githubusercontent.com/torvalds/linux/v6.12/drivers/usb/dwc2/hcd.c) · [Synopsys IP 目录](https://www.synopsys.com/dw/ipdir.php?c=dwc_usb_2_0_hs_otg_v4)
