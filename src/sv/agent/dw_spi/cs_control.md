# Chip Select Control

DW SPI 模板显式区分两种片选控制模式。

| 模式 | 枚举 | 默认 | 行为 |
| --- | --- | --- | --- |
| 硬件 CS | `HARDWARE_CS` | 是 | controller 通过 `SER.SER` 选择片选，sequence 不调用片选 callback。 |
| 软件 CS | `SOFTWARE_CS` | 否 | sequence 在 primitive transfer 边界调用 `set_chip_select(cs_id, selected)` callback，同时仍写 `SER.SER` 让控制器内部传输启动。 |

Python `software_cs` 默认关闭。关闭时不生成 `SOFTWARE_CS` 枚举、约束和 callback 代码；开启后 `settings.default_cs_control_mode` 仍默认为 `HARDWARE_CS`，`transfer_configuration.cs_control_mode` 可在单次传输中约束为软件控制。

## 支持矩阵

| 速度/模式 | 硬件 CS | 软件 CS | 原因 |
| --- | --- | --- | --- |
| 1x | 支持 | 支持 | 1x 固定为标准单线 SPI，软件在 primitive transfer 边界拉低/释放 CS 可以表达外设模型行为。 |
| 2x enhanced | 支持 | 未开放 | 当前 agent 将增强传输限定为硬件片选。 |
| 4x enhanced | 支持 | 未开放 | 当前 agent 将增强传输限定为硬件片选。 |

约束规则：

- `SOFTWARE_CS` 只允许 `host_mode == MASTER`。
- `SOFTWARE_CS` 只允许 `speed_multiplier == 1`。
- 1x 自动使用 standard；2x/4x 自动使用 enhanced，用户不单独配置 frame mode。
- 2x/4x 只使用 `HARDWARE_CS`。

开启 `software_cs` 并注册 callback 后，可调用 `sqr.rw_test(.speed_multiplier(1), .software_chip_select(1'b1))`。同名参数也适用于 `flash_read` 和 `flash_write`。单次传输使用 1x PIO。调用 `speed_test(.software_chip_select(1'b1))` 时，1x 子项使用软件 CS，2x/4x 子项使用控制器原生 CS，测试环境需要为两种模式切换 Flash 的 CS 来源。

## Transaction 边界

SPI flash 的 CS window 由协议操作决定：

- `WREN 0x06` 和 `CHIP_ERASE 0xC7` 等独立命令各占一个 CS window。读取状态寄存器时，`RDSR 0x05` 与返回数据共享一个 CS window。
- status-register write 也独立占用一个 CS window，例如 P25Q21L QPP 前的 `WRSR 0x01 + 0x00 + 0x02`。
- read 这类多阶段操作必须把 opcode、address、dummy、data 放在同一个 CS window 内；program/write 必须把 opcode、address、data 放在同一个 CS window 内，写流程不插入 dummy clock。
- `WREN 0x06` 与后续 page program 必须是两个 CS window：先发 `0x06` 并释放 CS，再发 program opcode + address + data。QPP 还需要在 `WRSR` 后再次 `WREN`，因为 WRSR 会清除 WEL。

DW SPI 的 native CS 有一个关键行为：`SER` 置位后传输可以自动开始；如果 TX FIFO 在一个 memory operation 中途变空，硬件 CS 可能提前释放，导致 flash 操作被截断。因此硬件 CS + PIO 必须先尽量预填 FIFO，并在 CS 有效期间及时补写 `DR0`，保证 FIFO 不被喂空。

flash write 的非 DMA PIO flow 不按 FIFO 容量拆成多个 program transaction。正确边界是 `WREN` 一个 CS window，随后整个 `program opcode + address + data` 一个 CS window；CPU/PIO 只是按 FIFO 状态慢慢补 `DR0`。当前模板用 `SR.TFNF` 轮询补 FIFO；后续可以升级为 TX FIFO threshold interrupt/refill 状态机。

## SER 与 Callback

即使选择 `SOFTWARE_CS`，模板仍然按 `cs_id` 写 `SER.SER`。这里的 `SER` 用于控制器内部传输选择和使能；软件 CS 表示外部片选行为由 callback 注入。

外设的实际 CS 由 GPIO、板级复用器或 testbench 中的 CS mux/override 驱动。软件模式下必须隔离原生 CS 对外设引脚的驱动，确保每根外设 CS 只有一个有效驱动源。callback 返回前应完成引脚电平切换，并满足器件要求的 CS 建立、保持和两次事务间隔。传输开始后即使原生 CS 因 FIFO 状态变化而释放，外设 CS 仍由软件保持。原生引脚的片选电平及 SCLK 是否暂停仍取决于控制器。

顺序：

1. 配置寄存器并保持 `SER.SER = 0`。
2. PIO 预填 DR0 或 DMA 准备完成。
3. `SOFTWARE_CS` 时先调用 `set_chip_select(cs_id, 1'b1)`。
4. 写 `SER.SER = cfg.ser` 启动/选择控制器内部传输。
5. 完成传输并等待 idle 或 DMA done。
6. 写 `SER.SER = 0`。
7. `SOFTWARE_CS` 时调用 `set_chip_select(cs_id, 1'b0)`。

## Callback Override

`dw_spi_callback` 的默认 `set_chip_select()` 会 `uvm_fatal`，用于要求软件 CS 场景必须 override。

```systemverilog
class my_spi_cb extends dw_spi_callback;
    `uvm_object_utils(my_spi_cb)

    virtual task set_chip_select(input int cs_id, input bit selected);
        cs_driver.set_selected(cs_id, selected);
    endtask
endclass
```

UVM callback 列表为空时，callback 宏不会调用 base callback。因此 sequencer 在软件 CS dispatch 前显式检查列表；没有已注册 callback 时直接 `uvm_fatal`。
