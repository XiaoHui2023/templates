# kit_sequencer

`kit_sequencer` 是 `sequencer` 的便捷 facade。

它只负责创建 req/seq、补默认参数、启动 sequence、检查返回状态是否成功。不要在 `kit_sequencer` 中实现寄存器配置、传输执行、scoreboard 比较或 callback 行为。

## 传输配置入参

flash 相关快捷入口可以输入单次传输配置。默认值由 Python model 生成；`dma_test.speed_multiplier` 默认使用支持的最高倍速。

| 参数 | 说明 |
| --- | --- |
| `speed_multiplier` | 本次传输使用 1/2/4 倍速；1x 自动为 standard，2x/4x 自动为 enhanced。 |
| `spi_mode` | SPI mode 0-3。 |
| `data_frame_bits` | 数据帧位宽。 |
| `cs_id` | 片选编号。 |
| `software_chip_select` | 仅在 Python 启用 `software_cs` 时出现。对 `flash_read`、`flash_write` 和 `rw_test`，传 1 为本次传输选择软件片选，传 0 沿用配置默认值。对 `speed_test`，传 1 只切换 1x 子项，传 0 使用硬件片选测试全部速度。 |
| `addr_bytes` | flash 地址阶段字节数。 |
| `use_dma` | 仅在 Python 开启内部或外部 DMA 时生成，默认 0。 |
| `axi_addr` | 仅内部 DMA 生成，DMA 访问系统内存的 4-byte 对齐 AXI buffer 地址，默认 `0x10000000`。 |

`flash_write`、`flash_read`、`rw_test` 和 `dma_test` 用传入参数约束 `host_configuration`。`speed_test` 按倍速创建同类配置包。frame mode 和 data lane 由倍速和指令包确定。

DMA 入口由 Python 配置裁剪：`internal_dma` 和 `external_dma` 不能同时开启；两者都关闭时 kit API 不出现 DMA 参数。

## 快捷入口

### 独立配置

`configure_flash_transfer` 用与 `rw_test` 相同的参数配置控制器的一次 Flash 传输。默认 `is_read=1` 配置读取，传 `is_read=0` 配置编程。`length` 是有效数据字节数，默认来自 Python 的 `default_rw_data_bytes`，初始值为 256，接收前导字节由指令规则计算。`address` 默认是零。任务没有输出参数。

```systemverilog
sqr.configure_flash_transfer(.is_read(1'b1), .length(256), .address(32'h1000), .speed_multiplier(1));
```

在控制器空闲时调用。完成后控制器已配置并启用，`SER` 保持为零。后续由自定义 sequence 负责写入 FIFO 或准备 DMA、控制片选、等待完成以及校验数据。Flash 的 WREN、QE 等前置命令也由自定义 sequence 安排。

DMA 配置通过 `use_dma=1` 选择，并指定 2x 或 4x。内部 DMA 可指定 `axi_addr`。这两个参数由对应的 Python DMA 开关生成。

旧名称 `configure_flash` 保留相同的参数顺序、参数名和默认值，调用时转发到 `configure_flash_transfer`。新代码使用正式名称。本次保留旧名，暂无移除日期。

### `init_registers`

根据一个 `transfer_req` 生成并写入本次传输需要的寄存器配置。

| 参数 | 类型 | 说明 |
| --- | --- | --- |
| `transfer_req` | `dw_spi_transfer_req` | 本次传输的协议形态和 payload |

### `flash_write`

启动 flash 写 flow。地址是 flash/model 地址，不是寄存器地址。`data` 必须非空；空队列不是合法 program 数据。

| 参数 | 类型 | 说明 |
| --- | --- | --- |
| `address` | `bit [31:0]` | flash 起始地址 |
| `data` | `bit [7:0] $` | 非空写入数据 |
| `speed_multiplier` | `int` | 可选传输配置 |
| `spi_mode` | `int` | 可选传输配置 |
| `data_frame_bits` | `int` | 可选传输配置 |
| `cs_id` | `int` | 可选传输配置 |
| `addr_bytes` | `int` | 可选传输配置 |
| `use_dma` | `bit` | 可选传输配置 |
| `axi_addr` | `bit [31:0]` | 可选 DMA AXI buffer 地址 |

### `flash_read`

启动 flash 读 flow。读回数据不从 kit API 输出；flow sequence 的返回字段和 scoreboard 路径负责校验。

| 参数 | 类型 | 说明 |
| --- | --- | --- |
| `address` | `bit [31:0]` | flash 起始地址 |
| `length` | `int` | 读长度 |
| `speed_multiplier` | `int` | 可选传输配置 |
| `spi_mode` | `int` | 可选传输配置 |
| `data_frame_bits` | `int` | 可选传输配置 |
| `cs_id` | `int` | 可选传输配置 |
| `addr_bytes` | `int` | 可选传输配置 |
| `use_dma` | `bit` | 可选传输配置 |
| `axi_addr` | `bit [31:0]` | 可选 DMA AXI buffer 地址 |

### `check_clocks`

启动可选时钟检查 operation。kit 检查 rsp 并在失败时报告 `uvm_error`。

默认检查 `hclk` 和 `ssi_clk` 是否高于各自最低频率 24MHz，容差 1%。`ssi_clk` 是控制器输入时钟；check_clock 不检查 `sclk_out`，也不会检查 `hclk` 与 `ssi_clk` 的频率关系。

### `rw_test`

启动读写测试场景：写入数据、读回数据，并把结果交给 scoreboard 自动比较。

`address` 默认是 0。`write_data` 默认是空队列；空队列表示随机生成一段写入数据，长度由 Python 配置 `default_rw_data_bytes` 决定，默认 256 字节。

| 参数 | 类型 | 说明 |
| --- | --- | --- |
| `address` | `bit [31:0]` | flash 起始地址，默认 0 |
| `write_data` | `bit [7:0] $` | 写入数据；空队列表示随机数据 |
| `speed_multiplier` | `int` | 可选传输配置 |
| `spi_mode` | `int` | 可选传输配置 |
| `data_frame_bits` | `int` | 可选传输配置 |
| `cs_id` | `int` | 可选传输配置 |
| `addr_bytes` | `int` | 可选传输配置 |
| `use_dma` | `bit` | 可选传输配置 |
| `axi_addr` | `bit [31:0]` | 可选 DMA AXI buffer 地址 |

## 边界

`kit_sequencer` 不提供通用 `reg_write` / `reg_read`。寄存器地址、通用读写策略、寄存器查找都由 regmodel 托管；DW SPI sequence/core 只在具体操作里设置明确的大写 REG/FIELD，并由所属 REG `read/write`。

`kit_sequencer` 不输出 `actual_read_data` 或 result。测试 sequence 会把读写结果送到 scoreboard，scoreboard 用内部 mem mirror 自动校验。

## Flash Defaults

普通读写使用 NOR 风格的指令，地址由 `flash_read` 和 `flash_write` 的使用者传入。默认配置采用 3 字节地址，可用 `addr_bytes=4` 选择 4 字节地址。

### `speed_test`

按 `max_speed_multiplier` 遍历 1x、2x、4x 的完整读写回读测试。地址和数据默认规则与 `rw_test` 相同；每种倍速使用不重叠地址，任一倍速失败即停止。

### `dma_test`

仅在 `internal_dma` 或 `external_dma` 开启时存在。每次只测试 `speed_multiplier` 指定的一种 enhanced 速度，默认使用 `max_speed_multiplier`；入口强制 DMA，不暴露 `use_dma`。内部 DMA 额外接受 `axi_addr`，`awlen/arlen` 固定为 15。外部 DMA mover 由 callback 注入。
