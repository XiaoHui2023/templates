# DWC2 寄存器与字段

下表使用 DWC2 公共名称和控制器基址相对偏移。截图后的 `B`、`BF` 多为 bench 命名后缀。目标 RAL 若保留这些名称，在总线适配器中映射；以目标版本手册和 RAL 的落位、读写类型为准。表中带 `n` 的寄存器按通道、端点或 FIFO 编号索引。

## 全局寄存器

| 寄存器 | 字段 | 位 | 含义 |
| --- | --- | --- | --- |
| GSNPSID 0x040 | ID、REVISION | 31:12、11:0 | 模板入口识别 0x4f542 这一 DWC OTG 签名，低位为核版本。 |
| GHWCFG1 0x044 | EP_DIR(n) | 2n+1:2n | 0 双向，1 IN，2 OUT，3 保留。 |
| GHWCFG2 0x048 | OP_MODE | 2:0 | 0 双角色 HNP+SRP，1 双角色 SRP，2 双角色，3/4 Device-only 有/无 SRP，5/6 Host-only 有/无 SRP，7 保留。截图 `MODEOPBF`。 |
| GHWCFG2 | ARCHITECTURE、HS_PHY_TYPE、FS_PHY_TYPE | 4:3、7:6、9:8 | 架构 0 Slave/PIO、1 外部 DMA、2 内部 DMA。HS PHY 0 无、1 UTMI+、2 ULPI、3 两者。FS PHY 0 无、1 独立、2 共享 UTMI、3 共享 ULPI。 |
| GHWCFG2 | NUM_DEV_EP、NUM_HOST_CHAN、DYNAMIC_FIFO | 13:10、17:14、19 | Device 非零端点数、Host 通道数减一、FIFO 可重分配。 |
| GHWCFG3 0x04c | XFER_SIZE_CNTR_WIDTH、PACKET_SIZE_CNTR_WIDTH、DFIFO_DEPTH | 3:0、6:4、31:16 | 实现的传输计数宽为字段值加 11，包计数宽加 4。DFIFO 单位为 32 位字。 |
| GHWCFG4 0x050 | UTMI_PHY_DATA_WIDTH、DED_FIFO_EN、NUM_IN_EPS | 15:14、25、29:26 | UTMI 宽度能力、专用 IN FIFO、非 EP0 IN FIFO 数。 |
| GAHBCFG 0x008 | GLBLINTRMSK、HBSTLEN、DMAEN | 0、4:1、5 | 位 0 置 1 开全局中断。HBSTLEN 编码 1 为 INCR；其寄存器值是 0x2。DMAEN 由内部 DMA 能力约束。 |
| GAHBCFG | NPTXFEMPLVL、PTXFEMPLVL | 7、8 | 非周期、周期 TX FIFO 空阈值。0 半空，1 空。只在配置要求时设置。 |
| GUSBCFG 0x00c | PHYIF、ULPI_UTMI_SEL、PHYSEL | 3、4、6 | UTMI 8/16 位、ULPI/UTMI 选择、独立 FS PHY 选择。板级环境在核心初始化阶段设置。 |
| GUSBCFG | SRPCAP、HNPCAP、USBTRDTIM | 8、9、13:10 | OTG 能力及周转时间。HNP 只允许 OP_MODE=0，SRP 允许 0/1/3/5。周转值由 PHY 和 SoC AHB 时钟决定。 |
| GRSTCTL 0x010 | RXFFLSH、TXFFLSH、TXFNUM、AHBIDLE | 4、5、10:6、31 | 在总线空闲后执行 FIFO 刷新。TXFNUM=16 选择全部 TX FIFO。写命令后轮询自清。 |
| GINTSTS / GINTMSK 0x014 / 0x018 | CURMODE、MODEMIS、OTGINT、SOF | 0、1、2、3 | CURMODE 只读，1 为 Host。MODEMIS、SOF 为事件。OTGINT 为 GOTGINT 汇总。 |
| GINTSTS / GINTMSK | ERLYSUSP、USBSUSP、USBRST、ENUMDONE | 10、11、12、13 | Device 提前挂起、挂起、总线复位和速度识别完成。确认使用 GINTSTS 对应位的 W1C。 |
| GINTSTS / GINTMSK | IEPINT、OEPINT、PRTINT、HCHINT | 18、19、24、25 | 端点、根端口、Host 通道汇总。通过子寄存器确认这些事件。 |
| GOTGINT 0x004 | SESENDDET、SESREQSUCSTSCHNG、HSTNEGSUCSTSCHNG、HSTNEGDET、ADEVTIMOUTCHG、DBNCDONE | 2、8、9、17、18、19 | 会话结束、SRP 成功状态变化、HNP 成功状态变化、HNP 检测、A-device 超时变化、防抖完成。对已观察且需要确认的位写 1。 |

## Host

| 寄存器 | 字段 | 位 | 含义 |
| --- | --- | --- | --- |
| HCFG 0x400 | FSLSPCLKSEL、FSLSSUPP、DESCDMA | 1:0、2、23 | 时钟选择 0=30/60 MHz、1=48 MHz、2=6 MHz。FSLSSUPP=1 限 FS/LS。Buffer DMA 清 DESCDMA。 |
| HFIR 0x404 | FRINT、RLDCTRL | 15:0、16 | 端口使能后更新 FRINT，保留 RLDCTRL。按 Linux DWC2 公式，FRINT=时钟 MHz×125−1（HS）或 ×1000−1（FS/LS）。 |
| HPRT 0x440 | PRTCONNSTS、PRTCONNDET、PRTENA、PRTENCHNG | 0、1、2、3 | 连接状态、连接事件、端口使能、使能变化。事件位 W1C。PRTENA 写 1 会禁用端口，普通控制写保留此位为 0。 |
| HPRT | PRTOVRCURRACT、PRTOVRCURRCHNG、PRTRES、PRTSUSP、PRTRST、PRTPWR、PRTTSTCTL、PRTSPD | 4、5、6、7、8、12、16:13、18:17 | 过流、过流变化、恢复、挂起、复位、端口电源、电气测试控制、检测速度（0 HS、1 FS、2 LS）。软件按独立写掩码区分控制与事件。 |
| HAINTMSK 0x418 | HAINTMSK[n] | n | 通道 n 的中断汇总使能。只打开提交的通道。 |
| HCCHARn 0x500+0x20n | MPS、EPNUM、EPDIR、LSPDDEV、EPTYPE、MULTICNT、DEVADDR、CHENA | 10:0、14:11、15、17、19:18、21:20、28:22、31 | 目标端点属性和启动命令。端点号宽 4 位。模板当前支持直连 Control/Bulk，MULTICNT=1。 |
| HCSPLTn 0x504+0x20n | SPLTENA | 31 | Split Transaction 使能。直连模式写 0。 |
| HCINTn / HCINTMSKn 0x508/0x50c+0x20n | XFERCOMPL、CHHLTD、AHBERR、STALL、NAK、ACK、NYET、XACTERR、BBLERR、FRMOVRUN、DATATGLERR | 0–10 | 状态和掩码分别写。通道确认写 HCINTn 的观测位。等待 CHHLTD 后检查完成位和错误位。 |
| HCTSIZn / HCDMAn 0x510/0x514+0x20n | XFERSIZE、PKTCNT、PID；DMAADDR | 18:0、28:19、30:29；31:0 | ID 0 DATA0、2 DATA1、3 为控制 SETUP（特殊事务也复用编码 3）。DMA 地址寄存器在 CHENA 之前写。 |

## Device

| 寄存器 | 字段 | 位 | 含义 |
| --- | --- | --- | --- |
| DCFG 0x800 | DEVSPD、DEVADDR、PERFRINT、DESCDMA | 1:0、10:4、12:11、23 | 速度 0 HS、1 经 HS PHY 的 FS、2 LS、3 独立 FS PHY 的 FS。DEVADDR 初始为 0。PERFRINT 是周期帧结束时点（0/1/2/3 对应 80%/85%/90%/95%），逐帧 SOF 使用 GINTMSK.SOF。 |
| DCTL 0x804 | SFTDISCON、CGNPINNAK、SGNPINNAK、CGOUTNAK、SGOUTNAK | 1、8、7、10、9 | 软断开和 NAK 命令。更新软断开时屏蔽 NAK 命令位。 |
| DSTS 0x808 | ENUMSPD | 2:1 | 0 HS、1 FS、2 LS、3 FS48。FS48 仍按 FS 选择 EP0 最大包长。 |
| DIEPMSK / DOEPMSK 0x810 / 0x814 | XFERCOMPL、EPDISBLD、AHBERR；TIMEOUT/SETUP | 0、1、2；3 | IN 位 3 为超时，OUT 位 3 为 SETUP。IN 另支持 INEPNAKEFF 位 6、NAK 位 13。 |
| DAINTMSK 0x81c | INEP(n)、OUTEP(n) | n、16+n | 起始启用 EP0 IN/OUT，在启动其他端点时打开对应位。 |
| DIEPCTLn / DOEPCTLn 0x900/0xb00+0x20n | MPS、USBACTEP、EPTYPE、TXFNUM、CNAK、SETD0PID、EPENA | 10:0、15、19:18、25:22、26、28、31 | TXFNUM 只用于 IN。EP0 MPS 是位 1:0 的编码 0/1/2/3 分别对应 64/32/16/8 字节。EP0 的端点类型固定 Control。 |
| DIEPINTn / DOEPINTn 0x908/0xb08+0x20n | XFERCOMPL、EPDISBLD、AHBERR、TIMEOUT/SETUP；STPKTRX | 0、1、2、3；15 | 位 15 为 EP0 OUT DMA SETUP 接收状态，按支持的核版本确认。TXFEMP（IN 位 7）是状态，只读。 |
| DIEPTSIZ0 0x910 / DOEPTSIZ0 0xb10 | XFERSIZE、PKTCNT；SUPCNT | 6:0、IN 20:19/OUT 19；OUT 30:29 | OUT EP0 SETUP 使用 24 字节空间、PKTCNT=1、SUPCNT=3；单个 SETUP token 携带 8 字节。 |
| DIEPTSIZn / DOEPTSIZn 0x910/0xb10+0x20n（n>0） | XFERSIZE、PKTCNT、MC | 18:0、28:19、30:29 | IN 非零端点用 MC=1。OUT 数据路径不写 MC。 |
| DIEPDMAn / DOEPDMAn 0x914/0xb14+0x20n | DMAADDR | 31:0 | 设置 32 位对齐 DMA 地址后，最后写 EPENA。 |

## FIFO

| 寄存器 | 字段 | 单位 |
| --- | --- | --- |
| GRXFSIZ 0x024 | RXFDEP 位 15:0 | 从 FIFO RAM 字地址 0 开始的 32 位字数。 |
| GNPTXFSIZ 0x028 | NPTXFSTADDR 位 15:0、NPTXFDEP 位 31:16 | 非周期 TX/Device EP0 IN 的起始地址和深度，均以 32 位字计。 |
| HPTXFSIZ 0x100 | PTXFSTADDR 位 15:0、PTXFDEP 位 31:16 | Host 周期 TX FIFO 起始字和深度。 |
| DPTXFSIZn 0x104+4(n−1) | INEPTXFSTADDR 位 15:0、INEPTXFDEP 位 31:16 | 设备 TX FIFO 编号 n 对应的起始字和深度，由 DIEPCTLn.TXFNUM 选择 FIFO 编号。端点 3/5 映射到 FIFO 1/2 时，写 DPTXFSIZ1/2。 |

[Linux v6.12 DWC2 寄存器定义](https://raw.githubusercontent.com/torvalds/linux/v6.12/drivers/usb/dwc2/hw.h) · [Linux Host 初始化、HFIR 与通道](https://raw.githubusercontent.com/torvalds/linux/v6.12/drivers/usb/dwc2/hcd.c) · [Linux Device 端点与枚举](https://raw.githubusercontent.com/torvalds/linux/v6.12/drivers/usb/dwc2/gadget.c) · [TinyUSB DWC2 Device Buffer DMA](https://github.com/hathach/tinyusb/blob/master/src/portable/synopsys/dwc2/dcd_dwc2.c)

[ST RM0383 USB OTG FS](https://www.st.com/resource/zh/reference_manual/dm00119316.pdf) 用于交叉验证 PFIVL、端口和状态语义。HFIR 的计数约定按实际 IP 版本确认。
