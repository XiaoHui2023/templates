# DesignWare USB 2.0 Agent

本模板生成 DWC2 UVM 寄存器驱动与 Sequence。环境提供 RAL 前门、PHY 和 USB USB 通信方。Agent 执行 Host 或 Device 初始化和 Buffer DMA。

- [结构、配置和 Sequencer 入口](agent_structure.md)
- [集成和场景示例](controller_usage.md)
- [DWC2 寄存器和字段](dwc2_registers.md)

在 templates 仓库根目录运行。

```powershell
python tools/build_dw_usb.py src/sv/agent/dw_usb/example.yaml .build/dw_usb/output --jinja-build <jinja_build>
python tools/check_dw_usb_sequence_layers.py
```

生成器先渲染并校验 `all.f`，再发布完整目录。原目录整体移至同级备份，已有手工改动也会随目录保留。仿真先编译 UVM，再以生成目录为工作目录读取 `all.f`。

在有 Verilator 和 UVM 源码的 Linux 环境中，可用 `sh tools/run_dw_usb_ral_probe.sh <generated> <uvm-src> <logs>` 复跑两组种子的 RAL 行为仿真。探针用本地寄存器和 DMA 内存模型校验驱动行为。
