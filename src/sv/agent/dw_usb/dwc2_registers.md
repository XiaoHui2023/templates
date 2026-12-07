# DW USB 寄存器接入

寄存器和字段来自目标环境提供的 RAL 模型。Core ID 检查需要寄存器句柄、frontdoor map、掩码和期望值。掩码同时应用于读值与期望值。读回值通过 `actual_id` 返回，访问失败保留 RAL 状态。

为目标补充寄存器操作时，先从对应 IP 版本资料或项目 RAL 确认字段名、位宽、访问类型和适用角色。尤其要核实端口控制中的写一清零位。包长约束按速度和传输类型查阅 USB 2.0 规范。

[USB 2.0 Specification](https://www.usb.org/document-library/usb-20-specification) · [Accellera UVM RAL](https://github.com/accellera-official/uvm-core/blob/main/src/reg/uvm_reg.svh)
