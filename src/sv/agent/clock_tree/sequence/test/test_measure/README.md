# test_measure

设置新目标后，配置寄存器并检查实际时钟。

```systemverilog
clk_agt.sqr.test_measure(.check_freq(1), .check_duty(0));
```

## 请求与步骤

请求包含 `tree`、`check_freq` 和 `check_duty`，两个检查选项默认均为 1。即使关闭频率和占空比，仍会检查活动状态。快捷 task 的旧位置参数迁移见 [sequencer 测量选项](../../../component/README.md#测量选项)。

1. 检查请求、tree与build状态。
2. 调用tree.configure，按当前目标随机化并配置。
3. 把tree和三个检查选项交给check_measure。
4. 两步都通过后返回rsp.ok=1。

配置失败或测量失败立即终止test。不需要重新配置时，直接使用check_measure。
