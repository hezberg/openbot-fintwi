# OpenBot FinTwi

PR01 为已有 PDF 与 OCR 缓存建立离线来源记录。输入需要独立核准的清单、原件、样本表、任务回执和识别结果。当前仅检查文件身份、回执状态和缓存一致性。逐页核对、卡片、搜索和云端服务见[开发基线](ROADMAP.md)。

## 先跑测试

在 Linux 上使用 Python 3.12 标准库。测试在临时目录中构造两类模拟输入，无需账号。文件锁和目录描述符依赖本地文件系统。测试用的 PDF 只模拟文件边界，不用于判断文档是否可渲染。

```sh
sha256sum -c BASELINE.sha256
PYTHONPATH=src python3 -B -m unittest discover -s tests -v
./fintwi import --help
```

## 离线导入

把原件和缓存放在只读输入目录，另选一个私有输出目录。两者不得互相包含。清单和本机配置放在仓库外。下面的环境变量由调用者指向自己的目录及文件。命令行路径相对当前工作目录解析，也可以使用绝对路径。设置 `PYTHON` 可以选择解释器。

```sh
./fintwi import --offline \
  --input "${INPUT_DIR:?}" --out "${ARCHIVE_DIR:?}" \
  --manifest "${PIN_FILE:?}" --layout "${LAYOUT_FILE:?}"
```

- `--input` 也可写成 `--shared`。省略 `--layout` 时使用[示例布局](examples/layout.json)所示的默认值。只需覆盖有差异的键。
- `originals` 和各提供方的 `root` 相对输入目录。样本表、回执和结果路径相对提供方目录。结果文件名允许一个 `{index}` 或 `{index:02}`，后者至少两位，左侧补零。索引从零开始，取值由样本表决定。
- 样本表的 `path` 建议相对原件目录。旧的绝对路径只在位于当前原件目录下时可读。迁移旧数据时，在私有副本中改用相对路径。程序不按同名文件猜测新路径。布局和样本不接受上级目录跳转或符号链接。
- 可选 `--locations` 接收按 PDF 指纹索引的私有 JSON 对象，每个值符合[来源契约](contracts/source.schema.json)的 ledger 定义。当前适配按日期分目录的台账，日期必须与原件父目录名一致。省略时保留已有定位信息。

## 输入约定

三组输入需来自可信来源。不能用待核验的回执自动生成核准清单。单个输入文件上限 128 MiB。一个批次内每个提供方使用一份样本表和一份回执快照，不要在导入过程中修改。

| 文件 | JSON 结构 |
|---|---|
| 核准清单 | 数组。每项包含 provider、index、sha256、size、pages、cache。sha256 为原件的小写十六进制摘要，size 为字节数，pages 为声明的页数，cache 按结果类别保存 SHA-256 |
| 样本表 | 数组。第 index 项包含 path、size、pages。可选 sha256 有值时须匹配 |
| 任务回执 | 以十进制序号字符串为键的对象。记录含 idx、size、pages、status 和下表的专用字段。status 必须为 stored |

| provider | cache 的键 | 回执额外要求 |
|---|---|---|
| mineru | zip | service_state 为 done，sha256、zip_sha256 匹配。压缩包内的内容列表和全文须与独立文件逐字节一致 |
| llamaparse | items、markdown | final_job_status 为 COMPLETED，sample_sha256、items_sha256、markdown_sha256 匹配 |

## 输出与回退

每个版本写入 `<输出目录>/<原件指纹>/<版本指纹>/source.json`。记录中的原件路径相对输入目录。来源版本由原件、大小、页数、提供方、缓存摘要和契约版本确定。加锁后写临时文件并原子替换。重复运行不会重写相同记录。停用命令即可停止登记，原件和旧记录保持可用。

终端只输出批次位置、提供方、序号、状态和必要的错误类别。created 表示新建，linked 表示增加来源，exists 表示已有记录。missing、review、failed 分别表示缺件、待核和读写失败。退出码 0 表示全部成功，2 表示存在未解决项或命令行参数错误，1 表示配置或运行失败。

## 扩展与隐私

仅调整路径时修改本地布局即可。新增兼容的回执格式时在 [layout.py](src/fintwi/layout.py) 登记字段和结果类型，同时更新来源契约、示例和合成测试。不同的文件校验逻辑放入 [source.py](src/fintwi/source.py)，登记和去重由 [registry.py](src/fintwi/registry.py) 负责。

公开仓库只接收代码、通用文档和合成示例。实际报告、缓存、关联标识、指纹、配置和日志均留在仓库外。忽略规则只能降低误加文件的可能，提交前仍须逐项检查差异与历史。
