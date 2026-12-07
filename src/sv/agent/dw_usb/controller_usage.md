# DW USB Agent 接入

父组件负责构建并锁定 RAL 模型，配置 map、总线适配器与 prediction，再把模型传入 `agent.settings.regmodel`。从该模型取得 ID 寄存器句柄及有效 map，连同芯片资料规定的掩码和期望值一起传给 `check_core_id`。

按目标 RAL 或 VIP 实现 `reset_host_port_seq.set_port_reset` 和 `transfer_seq.run_transfer`，用 UVM factory override 安装派生 Sequence。基类扩展点返回 `UVM_NOT_OK`。复位框架只负责断言、保持、释放和恢复等待。端口供电、速率识别、枚举和 DMA 由目标环境实现。

新增 Test Sequence 时，通过 Operation 或 Flow 编排并根据应答作出判定。Kit 只创建 Sequence、传参和返回应答。
