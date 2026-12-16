# 配置示例

| 输入文件 | 内容 |
| --- | --- |
| `../example.yaml` | 多型号节点、共享分频、多层 mux 和 PLL 参考路径。 |
| `normal.yaml` | 较小的可解时钟树。 |
| `initialization.yaml` | 启用必须目标，指定备用分频初值和同频输入的来源。 |
| `exclusion.yaml` | 正常与排除路径并存，共用寄存器只保留正常字段。 |
| `extreme.yaml` | 多层 mux 与并行分频的压力输入。 |
| `unsat.yaml` | 无解频率关系。 |
| `reg_bit_range.yaml` | 寄存器比特范围错误。 |
| `reg_missing_field.yaml` | 不存在的寄存器字段。 |

`initialization.yaml` 与 `exclusion.yaml` 使用 `normal.ralf` 中的寄存器定义；路径以输入 YAML 所在目录为起点。

## 分层输入

`layered/input.yaml` 先用 `logical.yaml` 直接导入两个 JSON 节点表，同名异值在应用覆盖前报错。随后依次应用 `exclude.yaml`、`regs/nodes.yaml` 和 `tsfs/nodes.yaml`，分别设置排除、寄存器绑定和频率或初始化约束。分层输入与 `exclusion.yaml` 生成相同的 C 和头文件，均为公共示例，不是 Bootes 生产输入。

使用支持 `!include_unique` 和输入相对 RALF 路径的 `jinja-build`，在仓库根目录运行：

```sh
jinja-build -t src/c/pll_mini -i src/c/pll_mini/example/layered/input.yaml -o .jinja-build-out/pll_mini_layered
```
