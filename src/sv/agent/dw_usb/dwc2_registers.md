# DW USB 寄存器接入

寄存器和字段来自目标环境提供的 RAL 模型。Core ID 检查需要寄存器句柄、frontdoor map、掩码和期望值。掩码同时应用于读值与期望值。读回值通过 `actual_id` 返回，访问失败保留 RAL 状态。若目标资料确认 `0xffff0000` 和 `0x4f540000` 对应所需兼容范围，可在调用时传入这组值。

为目标补充寄存器操作时，先从对应 IP 版本资料或项目 RAL 确认字段名、位宽、访问类型和适用角色。尤其要核实端口控制中的写一清零位。Device IN FIFO 深度、端点映射和硬件单位由目标 RAL 与平台配置共同决定，骨架不会为未配置端点分配 FIFO。USB 2.0 §5.8.3 规定 HS Bulk 的端点 MPS 为 512 字节，实际数据包可以较短。调用者从端点配置取得 MPS，目标传输 Sequence 按速度和传输类型校验。

[USB 2.0 Specification](https://www.usb.org/document-library/usb-20-specification) · [Accellera UVM RAL](https://github.com/accellera-official/uvm-core/blob/main/src/reg/uvm_reg.svh)
