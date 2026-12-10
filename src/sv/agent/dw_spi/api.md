# DW SPI 类接口

下表省略生成的类名前缀（默认 `dw_spi_`）。不列受保护方法、继承的 UVM 方法或工厂宏。派生类的构造器接受实例名；组件构造器另接受父组件。流程类和操作类均通过 `start(sequencer)` 启动，不直接调用 `body()`。

| 类 | 方法 | 参数与结果 |
| --- | --- | --- |
| `agent` | `build_phase` | `phase`：UVM 构建阶段；组装 settings、sequencer 和 scoreboard。 |
| `sequencer` | `build_phase` | `phase`：UVM 构建阶段；绑定运行时依赖。 |
| `sequencer` | `set_chip_select` | `cs_id, selected`：调用软件片选回调。 |
| `sequencer` | `reorder_bytes` | `data, is_read, reordered_data`：返回回调处理后的字节队列。 |
| `sequencer` | `cpu_read` | `addr, data, path`：按路径读取一个 32 位 CPU 字，`data` 为输出。 |
| `sequencer` | `cpu_write` | `addr, data, path`：按路径写入一个 32 位 CPU 字。 |
| `sequencer` | `start_external_dma` | `transfer_req`：交给外部 DMA 启动回调。 |
| `sequencer` | `finish_external_dma` | `transfer_req, read_data, ok`：返回外部 DMA 实际数据及结果。 |
| `callback` | `set_chip_select` | `cs_id, selected`：平台驱动软件片选。 |
| `callback` | `reorder_bytes` | `data, is_read, reordered_data`：默认保持原顺序。 |
| `callback` | `cpu_read` | `addr, data, path`：平台从指定访问路径返回一个 32 位字。 |
| `callback` | `cpu_write` | `addr, data, path`：平台向指定访问路径写入一个 32 位字。 |
| `callback` | `start_external_dma` | `transfer_req`：平台建立外部 DMA 传输。 |
| `callback` | `finish_external_dma` | `transfer_req, read_data, ok`：平台等待结束并返回数据和状态。 |
| `kit_sequencer` | `init_registers` | `transfer_req`：只应用单次操作的寄存器配置。 |
| `kit_sequencer` | `configure_flash` | `is_read=1, length=default_rw_data_bytes, address=0, host_args`：配置但不传输。 |
| `kit_sequencer` | `flash_write` | `address, data, host_args, dr_index=0, control_on_dr0=0`：写入字节队列。 |
| `kit_sequencer` | `flash_read` | `address, length, host_args, dr_index=0, data, control_on_dr0=0`：输出 DUT 读回队列 `data`。 |
| `kit_sequencer` | `check_clocks` | 无参数；检查已连接时钟。 |
| `kit_sequencer` | `rw_test` | `address=0, write_data={}, host_args, check_scoreboard=1, dr_index=0, control_on_dr0=0`：写后读校验。 |
| `kit_sequencer` | `speed_test` | `address=0, write_data={}, spi_mode, data_frame_bits, cs_id, addr_bytes, software_chip_select=0`：遍历速度。 |
| `kit_sequencer` | `dma_test` | `address=0, write_data={}, speed_multiplier=max_speed_multiplier, spi_mode, data_frame_bits, cs_id, addr_bytes, axi_addr`：单速 DMA 验证。 |
| `scoreboard` | `build_phase` | `phase`：建立内部内存镜像。 |
| `scoreboard` | `load_memh` | `filename, clear_first=1`：从 memh 加载预期数据。 |
| `scoreboard` | `load_hex` | `filename, clear_first=1, base_addr=0`：从纯十六进制文本加载数据。 |
| `scoreboard` | `apply_payload` | `gp, read_data`：对镜像执行通用数据包，返回读取数据。 |
| `scoreboard` | `record_expected_write` | `addr, data, label="expected_write"`：更新预期镜像。 |
| `scoreboard` | `check_actual_read` | `addr, actual, label="actual_read", expected_length=-1`：验证 DUT 数据及可选长度。 |
| `scoreboard` | `check_actual_write` | `addr, actual, label="actual_write"`：比较捕获的写入数据。 |
| `scoreboard` | `compare_actual` | `addr, actual, label="actual"`：按字节比较镜像。 |
| `mem` | `clear` | 无参数；清空镜像。 |
| `mem` | `write_bytes` | `addr, data`：从地址写入字节队列。 |
| `mem` | `read_bytes` | `addr, len, data`：输出指定长度的队列。 |
| `mem` | `compare_bytes` | `addr, expected, label="expected"`：比较指定地址的数据。 |
| `mem` | `load_memh` | `filename, clear_first=1`：加载带可选地址的 memh。 |
| `mem` | `load_hex` | `filename, clear_first=1, base_addr=0`：加载连续十六进制字节。 |
| `mem` | `dump_memh` | `filename`：将镜像导出为 memh。 |
| `register_config_builder` | `build` | `rq, cfg`：根据共享传输请求产生配置，`cfg` 为输出。 |
| `register_access` | `select_data_register` | `dr_index, control_on_dr0=0`：解析 RAL 数据寄存器及控制寄存器。 |
| `register_access` | `write_word_to_dr` | `data, ok, timeout_polls=0, is_control=0`：等待后写一个字。 |
| `register_access` | `read_word_from_dr` | `data, ok, timeout_polls=0`：等待后输出一个字及结果。 |
| `register_access` | `write_items_to_dr` | `data, reason, ok, control_count=0`：写入帧队列并按控制帧数量选择窗口。 |
| `register_access` | `read_dr_to_payload` | `payload, read_data, ok`：按已声明长度读取字节。 |
| `register_access` | `wait_idle` | `timeout_cycles, ok`：等待发送 FIFO 空且控制器空闲。 |
| `register_access` | `check_internal_dma_dones` | `ok`：返回内部 DMA 完成位检查结果。 |
| `register_access` | `select_hardware_chip` | `ser_value`：选择 SER 的片选位。 |
| `register_access` | `release_hardware_chip_selects` | 无参数；释放所有 SER 片选。 |
| `register_access` | `apply_configuration` | `cfg`：通过 RAL 应用寄存器配置。 |
| `transfer_request` | `update_print_summary` | `max_bytes=16`：刷新有效数据的日志摘要。 |
| `flash_command_adapter` | `create_memory_command` | `cfg, is_read`：选取并随机化命令包。 |
| `flash_command_adapter` | `populate_transfer_req` | `op_req, command, cfg, addr, payload_command, payload_data, requested_payload_length, use_dma`：填充已创建的操作请求。末项仅在生成 DMA 功能时存在。 |
| `check_clock_seq` | `body` | 无形参；读取 `req`，输出时钟检查结果 `rsp`。 |
| `fifo_word_seq` | `body` | 无形参；读取 `req`，输出单字数据及 `rsp.ok`。 |
| `init_registers_seq` | `body` | 无形参；读取 `req.transfer_req`，输出 `rsp.cfg` 和状态。 |
| `transfer_seq` | `body` | 无形参；执行 `req` 并在 `rsp` 中返回结果。 |
| `flash_write_enable_seq` | `body` | 无形参；使用 `configuration` 发送 WREN，输出 `ok`。 |
| `flash_enable_qe_seq` | `body` | 无形参；按 `configuration` 写 QE，输出 `ok`。 |
| `flash_write_seq` | `body` | 无形参；使用地址、数据及配置，输出 `ok`。 |
| `flash_read_seq` | `body` | 无形参；使用地址、长度及配置，输出数据和 `ok`。 |
| `rw_test_seq` | `body` | 无形参；根据地址、测试数据及配置写后读。 |
| `speed_test_seq` | `body` | 无形参；遍历已生成的速度并聚合验证结果。 |
| `dma_test_seq` | `body` | 无形参；按配置运行单速 DMA 写后读。 |

`host_args` 按顺序包含 `speed_multiplier`、`spi_mode`、`data_frame_bits`、`cs_id`、`addr_bytes`，默认值来自生成配置。有 DMA 时普通入口带 `use_dma=0`；内部 DMA 生成 `axi_addr=0x10000000`；软件片选支持开启时普通入口生成 `software_chip_select=0`。回调和 sequencer 中的条件入口也只在对应功能开启时生成。

## 目录及数据类

| 目录 | 文件与类 |
| --- | --- |
| `top/` | `interface`、`clock_if`、`interrupt_if` 是接口类型，不是类；见 [端口和方法](top/interface.md)。 |
| `component/` | `agent`、`sequencer`、`kit_sequencer`、`scoreboard`、`callback`。 |
| `core/` | `mem`、`register_access`、`register_config_builder`。 |
| `model/` | `base_object`、`base_item`、`settings`、`configuration`、`transfer_configuration`、`host_configuration`、`slave_configuration`、`transfer_request`、`flash_command_adapter`。配置字段见 [数据模型](model.md)。 |
| `model/flash_command/` | `flash_command` 和 `write_enable`、`write_status_qe`、`page_program`、`dual_page_program`、`quad_page_program`、`read1x`、`read2x`、`read4x` 对应的 `*_flash_command` 数据类。 |
| `sequence/` | `base_seq` 提供带类型的共用 sequence 基类。 |
| `sequence/operation/` | `check_clock`、`fifo_word`、`init_registers`、`transfer` 各有 `req.sv`、`rsp.sv` 和 `op.sv`，分别提供 `*_req`、`*_rsp`、`*_seq`。 |
| `sequence/flow/` | `flash_write_enable_seq`、`flash_enable_qe_seq`、`flash_write_seq`、`flash_read_seq`。 |
| `sequence/test/` | `rw_test_seq`、`speed_test_seq`、可选的 `dma_test_seq`。 |

## 操作请求与应答

| 操作 | 请求 | 应答与顺序 |
| --- | --- | --- |
| `check_clock` | `check_hclk, check_ssi_clk` 选择被测时钟；`min_hclk_hz, min_ssi_clk_hz, tolerance_ppm` 指定各自判定下限。 | 在可采样时测量并比较下限，返回 `hclk_connected, ssi_clk_connected, hclk_hz, ssi_clk_hz, ok`。不比较两时钟比例。 |
| `fifo_word` | `is_read=1, dr_index=0, timeout_polls=0, write_data=0`；轮询值为零时使用 settings 上限。 | 先按 RAL 解析 DR，再等待 `SR.RFNE` 或 `SR.TFNF`，最后读写一个字。返回 `ok, read_data`；超时不访问 DR，缺失窗口报 fatal。不切换片选。 |
| `init_registers` | `transfer_req` 传入单次事务的参数包。 | 先推导，再应用配置；最后返回 `ok, cfg`。不发送 FIFO 数据。 |
| `transfer` | `transfer_req` 属于 operation 层，继承 `transfer_request` 的数据、协议和选项字段。 | 解析窗口、计算及应用配置、执行 PIO 或 DMA、等待与清理，再返回 `ok, read_data`。详细阶段见 [传输流程](sequence/flows.md)。 |

## 生成配置与运行时配置

| 生成配置 | 默认值与作用 |
| --- | --- |
| `class_prefix, regmodel_type, ssi_variant` | `dw_spi_, dw_spi_regmodel, PSSI`；分别决定类型名、注入的 RAL 类型及 IP 类型。 |
| `default_speed_multiplier, max_speed_multiplier, default_data_frame_bits` | `4, 4, 8`；控制默认和生成上限，帧宽允许 4–32 位。 |
| `num_cs, default_cs, default_spi_mode` | `4, 0, 0`；控制片选数量、默认片选和时钟模式。 |
| `default_cs_control_mode, default_completion_mode` | `HARDWARE_CS, PREFER_INTERRUPT_COMPLETION`；分别选择片选和完成策略。 |
| `default_addr_bytes, default_rw_data_bytes` | `3, 256`；Flash 地址长度和空队列测试时的随机字节数。 |
| `target_sclk_hz, min_hclk_hz, min_ssi_clk_hz, clock_check_tolerance_ppm` | `6 MHz, 24 MHz, 24 MHz, 10000 ppm`；用于分频和最低时钟检查。 |
| `interrupt_timeout_margin_percent, interrupt_timeout_extra_ssi_clk_cycles, fifo_status_timeout_ssi_clk_cycles` | `50, 1024, 256`；完成等待的百分比余量、固定余量和单次 FIFO 等待轮询上限。 |
| `fifo_depth_bytes, ctrlr1_ndf_max, default_tx_fifo_threshold, default_rx_fifo_threshold` | `32, 65535, 0, 0`；FIFO 深度、NDF 编码上界和收发阈值。 |
| `support_rx_sample_delay, default_rx_sample_delay_ns` | `true, 0`；生成采样延迟支持和默认延迟。 |
| `software_cs, byte_reorder, internal_dma, external_dma` | 全部默认关闭；两个 DMA 开关互斥。 |
| `support_master, support_slave, support_general_spi, support_flash_spi` | 全部默认开启；选择允许生成的模式和协议。 |
| `memh_max_bytes_per_line` | `16`；镜像导出时每行的最大字节数。 |

`settings` 注入 `regmodel` 和 `vif`，并提供时钟、FIFO、等待和完成策略默认值。`transfer_configuration` 及其主从机子类配置单次事务：模式、线速、帧宽、片选、地址长度、`dr_index`、`control_on_dr0` 和可选 DMA。`transfer_request` 附带数据包、操作码、指令和地址线宽、dummy 和接收跳过长度；底层 `configuration` 对应本次寄存器字段，包含传输模式、指令和地址编码、`DFS/NDF/BAUDR` 的计算输入或结果、FIFO 阈值、中断掩码、采样延迟及可选 DMA 配置。
