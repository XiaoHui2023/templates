# RW Test

## 输入

| 字段 | 作用 |
| --- | --- |
| `addr` | CMD17/18/24/25 argument 来源，默认 0 |
| `rd` / `wr` | 启用读、写，默认都打开。启用读后至少选择单块读或多块读 |
| `rd_single` / `rd_multi` | 单块读或多块读 |
| `wr_single` / `wr_multi` | 单块写或多块写 |
| `rd_multi_block_count` / `wr_multi_block_count` | 多块读写块数，默认 1 |
| `rd_blocking` | PIO 阻塞读模式，不选择读操作；MSHC 默认 0，mobile_storage SDIO 默认 1 |
| `data_width` / `bus_speed_mode` | 传输前切换的总线位宽和速度 |
| `dma_enable` / `dma_sel` | 数据搬运方式；仅 `enable_dma: true` 时生成 |
| `should_compare` | 是否比较读数据；默认仅同时读写时打开 |
| `wp` | 写保护场景；写命令不更新 scoreboard expected memory |
| `auto_clock_phase` | eMMC 专用。默认关闭，通过 `rw_test(.auto_clock_phase(1))` 开启 |

## 流程

未初始化先执行 `initial_seq`，再执行 `switch_bus_seq`。eMMC 分区配置非默认时发送 `switch_partition_config_command_seq`。写完成后记录期望数据；读完成后按 `should_compare` 决定是否比较。
序列启动时会开启本 agent 使用的 RAL 根 map 的自动预测，直接启动和 `sqr` 快捷方式一致。同一笔事务不要再交给外部 predictor；硬件状态等待仍以本次读回为准。

默认执行单块写，再执行单块读并比较。只写、只读默认不比较；需要只读比较时显式约束 `should_compare == 1`。

## 自动调相

1. 将同一根卡时钟的芯片输出点接到 `link_chip_clk`，卡输入点接到 `link_card_clk`。不连接 DAT 或 DS，不使用 `force`。
2. 初始化打开卡时钟后，测量两处 400 kHz 时钟的单程延迟，每个接口整次仿真只尝试一次。首次上电时，测量时间从已有等待中扣除。配对以传播延迟小于半个上电时钟周期为前提。
3. `rw_test(.auto_clock_phase(1))` 只开启调相，不触发测量。无有效测量结果时正常读写，不调相也不补测。若先通过 `initial_card()` 初始化，后续读写直接使用其测量结果。
4. 在已注册的总 callback 中重写 `apply_link_phase(int bus_speed_mode, int frequency_hz, longint one_way_delay_fs)`。卡完成模式切换后、设置该轮目标频率前调用。参数是目标模式、目标频率（Hz）和实测单程延迟（fs）。速度遍历复用同一个延迟值。

平台负责根据实际时钟路径换算并完成寄存器配置，回调不返回确认位。需要角度时可按 `360 × 单程延迟(fs) × 目标频率(Hz) / 1e15` 换算，例如 200 MHz、350 ps 得 25.2°。只有返程与出程延迟相等时，才可用单程的两倍估算往返。

换算沿用低速测得的传播延迟，前提是切速不改变观测点之间的物理路径或延迟模型。它不包括卡内部响应时间、DAT/DS 偏斜，也不替代 CMD21 tuning。未接线、停钟或周期不稳定时不调用回调。已经进入调相但未重写回调时，基类报 `CLOCK_PHASE` fatal。
