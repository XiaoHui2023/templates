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

`configure_flash` 用与 `rw_test` 相同的传输配置参数配置一次 Flash 传输。默认 `is_read=1` 配置读取，传 `is_read=0` 配置编程。`length` 是有效数据字节数，默认来自 Python 的 `default_rw_data_bytes`，初始值为 256，接收前导字节由指令规则计算。`address` 默认是零。任务没有输出参数。

```systemverilog
sqr.configure_flash(.is_read(1'b1), .length(256), .address(32'h1000), .speed_multiplier(1));
```

在控制器空闲时调用。完成后控制器已配置并启用，`SER` 保持为零。后续由自定义 sequence 负责写入 FIFO 或准备 DMA、控制片选、等待完成以及校验数据。Flash 的 WREN、QE 等前置命令也由自定义 sequence 安排。

DMA 配置通过 `use_dma=1` 选择，并指定 2x 或 4x。内部 DMA 可指定 `axi_addr`。这两个参数由对应的 Python DMA 开关生成。

### `init_registers`

根据一个 `transfer_req` 生成并写入本次传输需要的寄存器配置。

| 参数 | 类型 | 说明 |
| --- | --- | --- |
| `transfer_req` | `dw_spi_transfer_req` | 本次传输的协议形态和 payload |

### `flash_write`

启动 flash 写 flow，不更新或比较 scoreboard。地址是 flash/model 地址，不是寄存器地址。`data` 必须非空；空队列不是合法 program 数据。

| 参数 | 类型 | 说明 |
| --- | --- | --- |
| `address` | `bit [31:0]` | flash 起始地址 |
| `data` | `bit [7:0] [$]` | 非空写入队列 |
| `dr_index` | `int` | PIO 访问的 DR 编号，默认 0 |
| `speed_multiplier` | `int` | 可选传输配置 |
| `spi_mode` | `int` | 可选传输配置 |
| `data_frame_bits` | `int` | 可选传输配置 |
| `cs_id` | `int` | 可选传输配置 |
| `addr_bytes` | `int` | 可选传输配置 |
| `use_dma` | `bit` | 可选传输配置 |
| `axi_addr` | `bit [31:0]` | 可选 DMA AXI buffer 地址 |

### `flash_read`

启动 flash 读 flow，不访问 scoreboard。末尾新增必传队列 `data`，旧调用需补 `.data(rx)`。成功时返回实际读回字节，已去掉协议前导字节并应用读排序回调（若启用）。传输或字节数检查失败时报告 UVM error，输出为空。

| 参数 | 类型 | 说明 |
| --- | --- | --- |
| `address` | `bit [31:0]` | flash 起始地址 |
| `length` | `int` | 读长度 |
| `dr_index` | `int` | PIO 访问的 DR 编号，默认 0 |
| `data` | `output bit [7:0] [$]` | 实际读回队列 |
| `speed_multiplier` | `int` | 可选传输配置 |
| `spi_mode` | `int` | 可选传输配置 |
| `data_frame_bits` | `int` | 可选传输配置 |
| `cs_id` | `int` | 可选传输配置 |
| `addr_bytes` | `int` | 可选传输配置 |
| `use_dma` | `bit` | 可选传输配置 |
| `axi_addr` | `bit [31:0]` | 可选 DMA AXI buffer 地址 |

```systemverilog
bit [7:0] rx[$];
sqr.flash_read(.address(32'h1000), .length(16), .dr_index(3), .data(rx));
```

`dr_index=0` 使用 `DR0`。其他索引在 `DR0` 所属的寄存器模型块查找同名 `DRn`，不计算总线地址；负值或找不到同块寄存器属于平台配置错误，在该 PIO transaction 配置前报告 `UVM_FATAL`。PIO 的命令、地址、补 FIFO 和读回使用同一选择；WREN/QE 等前置 transaction 沿用该选择。DMA 数据仍来自 DMA buffer；外部 DMA 读取前的 PIO 控制字使用所选 DR。
当 `flash_write`、`flash_read` 或 `rw_test` 传入 `.control_on_dr0(1)` 时，PIO 控制项及 WREN/QE 使用 `DR0`，数据项使用 `dr_index`。发送控制项和数据项仍共用同一个片选窗口；默认值为 `0`，保留同一 DR 的原有用法。DMA 的数据搬运不经过此选择。

### 单字 FIFO 与控制命令

`fifo_word_seq` 在已配置的控制器上访问一个原始 32 位 FIFO 字。启动前设置 `req.is_read`（默认 `1`）、`req.dr_index`（默认 `0`）、`req.timeout_polls`（默认 `0`，使用 settings 的 FIFO 轮询上限）；写入时设置 `req.write_data`。传输前等待对应的 `SR` 位，启动结束后读取 `rsp.ok` 和 `rsp.read_data`。该 sequence 不设置帧宽或片选，不拆字节，不重排，也不访问 scoreboard。

`flash_write_enable_seq` 发送 WREN。`flash_enable_qe_seq` 复用 WREN 后发送当前 flash profile 的 QE 状态写命令。两者接收 `transfer_configuration`，通过 `ok` 返回结果。

`rw_test` 可传入 `dr_index` 和 `control_on_dr0` 验证窗口路由，仍按现有字节 API 在同一 flash 地址写后读。独立 32 位 FIFO 访问和普通 flash 字节传输是不同入口；IP 外的读写交换由平台管理。

### `check_clocks`

启动可选时钟检查 operation。kit 检查 rsp 并在失败时报告 `uvm_error`。

默认检查 `hclk` 和 `ssi_clk` 是否高于各自最低频率 24MHz，容差 1%。`ssi_clk` 是控制器输入时钟；check_clock 不检查 `sclk_out`，也不会检查 `hclk` 与 `ssi_clk` 的频率关系。

### `rw_test`

启动读写测试场景：写入数据、读回数据，默认由 test 记录期望内容并交给 scoreboard 比较。`check_scoreboard=0` 跳过镜像更新和比较，仍检查传输状态和读回长度。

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

只有独立读入口 `flash_read` 输出字节队列。测试入口仍不输出 `result` 或读回数据。

## Flash Defaults

普通读写使用 NOR 风格的指令，地址由 `flash_read` 和 `flash_write` 的使用者传入。默认配置采用 3 字节地址，可用 `addr_bytes=4` 选择 4 字节地址。

### `speed_test`

按 `max_speed_multiplier` 遍历 1x、2x、4x 的完整读写回读测试。地址和数据默认规则与 `rw_test` 相同；每种倍速使用不重叠地址，任一倍速失败即停止。

### `dma_test`

仅在 `internal_dma` 或 `external_dma` 开启时存在。每次只测试 `speed_multiplier` 指定的一种 enhanced 速度，默认使用 `max_speed_multiplier`；入口强制 DMA，不暴露 `use_dma`。内部 DMA 额外接受 `axi_addr`，`awlen/arlen` 固定为 15。外部 DMA mover 由 callback 注入。
