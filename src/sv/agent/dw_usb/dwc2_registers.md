# DWC2 寄存器和字段

目标 RAL 提供寄存器和前门，生成的 `core/registers.sv` 定义经典 DWC2 布局的偏移和掩码。项目字段拼写依 IP 修订版而定。表中的 W1C 事件写 1 应答。

| 子系统 | 寄存器 | 使用的字段 |
| --- | --- | --- |
| 标识与能力 | GSNPSID、GHWCFG1–4 | Core ID、端点方向、DMA architecture、PHY 类型、通道数、端点数、动态 FIFO、总深度及传输计数位宽 |
| 全局配置 | GAHBCFG、GUSBCFG、GRSTCTL | DMAEN、GLBL_INTR_EN、PTXFEMPLVL、NPTXFEMPLVL、HNPCAP、SRPCAP、USBTRDTIM、AHBIDLE、FIFO flush |
| 全局中断 | GINTSTS、GINTMSK、GOTGINT | CURMODE、USBRST、ENUMDONE、USBSUSP、ERLYSUSP、SOF、HCHINT、PRTINT、IEPINT、OEPINT、OTGINT、MODEMIS |
| FIFO | GRXFSIZ、GNPTXFSIZ、HPTXFSIZ、DPTXFSIZn | RX depth、TX Start Address 和 FIFO Depth，单位为 32 位字。设备 IN 通过 DIEPCTLn.TXFNUM 选 FIFO |
| Host 端口 | HCFG、HFIR、HPRT | FSLSSUPP、FSLSPCLKSEL、FRINT、PRTCONNSTS、PRTCONNDET、PRTENA、PRTENCHNG、PRTOVRCURRACT、PRTRST、PRTPWR、PRTSPD |
| Host 通道 | HAINTMSK、HCCHARn、HCSPLTn | 通道中断 mask。MPS、EPNUM、EPDIR、LSPDDEV、EPTYPE、MULTICNT、DEVADDR、CHENA。直连时关闭 split |
| Host DMA | HCINTn、HCINTMSKn、HCTSIZn、HCDMAn | XFERCOMPL、CHHLTD、AHBERR、XFRSIZ、PKTCNT、PID、DMA 地址。在 HCINTn 应答事件 |
| Device 全局 | DCFG、DCTL、DSTS | DEVSPD、DEVADDR、PERFRINT、SFTDISCON、ENUMSPD |
| Device 中断 | DAINTMSK、DIEPMSK、DOEPMSK、DIEPINTn、DOEPINTn | IN/OUT 端点 mask、XFERCOMPL、EPDISBLD、AHBERR、IN timeout、OUT SETUP。应答各端点状态 |
| Device DMA | DIEPCTLn、DOEPCTLn、DIEPTSIZn、DOEPTSIZn、DIEPDMAn、DOEPDMAn | MPS、EPTYPE、USBACTEP、CNAK、EPENA、传输长度、包计数、EP0 SETUP count、DMA 地址 |

HPRT.PRTCONNSTS 是连接状态，PRTCONNDET 是变化事件。端口普通写入屏蔽 W1C 位。HFIR.FRINT 按实际 PHY 周期和帧长推导，HS 微帧为 125 µs，FS/LS 帧为 1 ms。

DSTS.ENUMSPD 决定 Device EP0 规则。HS 是 64 字节，LS 是 8 字节，FS 可用 8/16/32/64 字节。LS 禁用 Bulk，HS Bulk MPS 为 512 字节。DMA 接收可能按整包编程。缓冲容量、请求长度与实际接收长度分别计算。

[DWC2 寄存器定义](https://github.com/torvalds/linux/blob/v6.12/drivers/usb/dwc2/hw.h) · [DWC2 能力与参数](https://github.com/torvalds/linux/blob/v6.12/drivers/usb/dwc2/params.c) · [USB 2.0 规范](https://www.usb.org/document-library/usb-20-specification)
