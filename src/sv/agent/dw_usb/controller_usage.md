# DW USB 集成与用例

环境在 build 阶段为 Agent 的 `settings` 提供已锁定的 DWC2 RAL block 及 map。环境的 Adapter 和 bus sequencer 绑定在 map，或由环境提供各寄存器的自定义前门。Controller 按选定 map 的相对偏移查找 32 位寄存器。环境完成 SoC 复位、PHY 配置和角色选择，Agent 检验当前角色。

DMA 请求接收已分配的总线地址及容量。SET_ADDRESS 和接收校验还需要 8 位 `dma_memory` 与 `dma_map`。它们应访问控制器使用的同一份缓冲。`dma_memory_base` 是 DMA 总线侧起始地址，可独立于 UVM map 的 CPU 地址。

```systemverilog
dw_usb_host_set_address_req req;
dw_usb_host_setup_smoke_rsp rsp;

req = dw_usb_host_set_address_req::type_id::create("req");
req.speed = dw_usb_controller_types::HIGH_SPEED;
req.max_packet_bytes = 64;
req.dma_bus_addr = setup_dma_addr;
req.capacity_bytes = setup_dma_capacity;
req.channel = available_channel;
req.channel.rand_mode(0);
if (!req.sample(seed))
    `uvm_fatal("USB_REQ", "Unable to randomize SET_ADDRESS")
usb.sqr.host_setup_smoke(req, rsp);
```

`host_bulk_dma` 与 `device_enum_dma` 共用 `receive_test_req`。先填入类型化 transfer 请求，设置速度、DMA 地址、缓冲容量与长度上限。随机化端点、通道和长度后，用 sample(seed) 按长度生成期望字节。场景同时安排USB 通信方发送相同数据。Test 读取 DMA 写入的 SRAM，校验长度和数据，首个错误位置返回 `mismatch_index`。Seed 用于复现。也可用 factory 子类或行内约束选择请求。Host Bulk 测试从已初始化且USB 通信方端点已经配置的状态开始。

## 适用范围

| 条件 | 范围 |
| --- | --- |
| 角色 | Host、Device，独立运行 |
| 速度 | HS、FS、LS。实际组合取决于 PHY、角色和目标硬件 |
| 传输 | 直连 Control 与 Bulk Buffer DMA。LS 仅 Control，测试提供 Bulk 接收 |
| 快速复位 | 50 µs / 10 µs 是加速仿真默认值，协议时序联调使用平台参数 |

SET_ADDRESS 执行地址 0 的控制事务。完整枚举需要目标的 USB 类描述符与标准请求响应。HNP/SRP 能力位可配置。角色协商、分割事务、等时与中断端点、Descriptor DMA、FIFO PIO 和 USB 3.x 属于待扩展范围。[USB 2.0 规范](https://www.usb.org/document-library/usb-20-specification)

旧 Core ID 参数移到 settings，标量传输入口改为 `transfer_req`，`reset_host_port()` 保持无参。
