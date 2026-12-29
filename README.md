# OpenBot FinTwi

PR01 为已有 PDF 与 OCR 缓存建立离线来源记录。输入需要独立核准的清单、原件、样本表、任务回执和识别结果。当前仅检查文件身份、回执状态和缓存一致性。逐页核对、卡片与搜索见下方。后续云端服务见[开发基线](ROADMAP.md)。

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

## PR02 至 PR04 本地流水线

沿用上面的输入和私有输出。Python 3.12 环境按 requirements.txt 安装依赖。SQLite 需要 FTS5 和 trigram。下面从项目根目录运行，路径可包含空格。输出必须保存在受信任的私有目录。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
export PYTHONPATH="$PWD/src"
.venv/bin/python -B -m unittest discover -s tests
.venv/bin/python -B -m fintwi.build --input "${INPUT_DIR:?}" --out "${ARCHIVE_DIR:?}" \
  --manifest "${PIN_FILE:?}" --layout "${LAYOUT_FILE:?}"
.venv/bin/python -B -m fintwi.search rebuild --archive "$ARCHIVE_DIR" \
  --index "${INDEX_DIR:?}" --scope "${SCOPE_FILE:?}"
.venv/bin/python -B -m fintwi.search search --index "$INDEX_DIR" "example"
```

### 逐页记录与卡片

- sources 保存登记结果。documents 下按原件指纹和版本隔离。current 指向最近成功的版本。保留上一版，单篇失败不会切换。重试可使用只含失败项的核准清单。输入变化后须重新核准。修改处理逻辑时提升对应版本号。
- pages.jsonl 中 raw 是识别页文本，blocks 是原块，text 是阅读顺序文本。spans 按原始物理页号和从零开始、右端不包含的字符区间回查。matched 表示与原生文字去空白后唯一匹配，ordered 只核过任务页序，review 标记页界或版面待核。原生文字只校对，不补写。
- report.json 与 card.md 同版。阅读版保留研究文字。表格、图形默认关联整页 PNG，图形估值不进入指标。当前自动数值解析仅覆盖特定英文出口量、美元单价及同比句式。其他数字查原文。原件、原始识别和私人配置须分别备份。
- 可选 --review 指向私有 JSON 对象。键为文档指纹，值可含 label 编目题名、summary 人工摘要数组（page、quote、text）、exclude 按页码字符串列出剔除的块序号、figures 按页号和块号以连字符连接为键。图注 description 和人工核过的 rect 以 PDF 左上角为原点，用点为单位，顺序为左、上、右、下。块号从零开始，页号从一开始。只接受有依据的摘要引文。裁图缺框、旋转或尺寸不符时保留整页。整页可能含联系方式和声明，不可直接公开。
- feed.preview 仅供已授权的台账快照离线比对，传入行、已见文件标识集合和按指纹组织的已核验记录。没有轮询、下载、外部调用或写回。

### 检索与隔离

- 由管理员制作 scope 文件。它是一个 JSON 对象，键为文档指纹，值为允许的物理页号数组。空对象生成空索引。部分授权跳过待核页，没有首页权限时隐藏标题、机构、日期和关联指标。只给读者对应的只读索引，禁止把私有档案或其他权限目录一并共享。程序不提供账号认证。撤权需同时收回旧副本。
- 检索用 --since、--until 限定 ISO 日期，--institution 精确指定机构，--doc 和 --page 限定位置，--metric 过滤指标，--limit 控制数量。搜索结果的指标属于命中页，须核对 subject、area、period 和 evidence。图片相对 documents 下的文档版本目录定位。查阅图片需要对应授权。
- 默认字面匹配。可传 --aliases 指定人工词组表，例如 {"设备订单":[["设备","equipment"],["订单","orders"]]}。同组词任选其一，各组必须在同页命中。只展开精确配置的问句。摘要不参与命中。
- 每次重建从当前报告和图片验证开始。写入临时 SQLite 文件并检查后原子替换，失败保留旧文件。升级前为同一授权范围另建一个索引目录以便回退。不要让读者自行执行重建或选择其他索引。测试只使用合成材料。

### 收尾分支升级与回退

参见 [当前进度](STATUS.md)。先保留旧程序、归档和索引。按上述命令在新的私有目录建卡及建索引。旧版无 manifest.json，不能直接混用。失败时继续使用原程序及其原索引。
同版程序可用 fintwi.integrity.activate(root, document, revision) 恢复已校验的归档版本，随后另建同一授权范围的索引，复查后由管理员切换。root 使用绝对 Path，后两项为文档和版本指纹。

查询结果的 warnings 包含页面异常和表格 OCR 提醒。verified 为 false 的内容只供核查。受信调用方用 fintwi.search.authorized_image(root, index, document, page, name) 读取命中页的图片字节，未授权返回 None。root 和 index 必须由管理员固定，调用方不得自行传入路径。不能直接共享归档目录。

### 按证据定位的搜索

本分支变更了卡片和 SQLite 格式。用上面的 build 与 rebuild 命令在独立目录重建，保留旧版程序及索引供回退。不要直接用新查询程序打开旧索引。

- 原文保留在 text。parts 按阅读顺序保存块号、文字、是否表格。搜索额外识别转义百分号、全角百分号及百分比公式。仅当列名明确提供百分比单位时，为纯数字单元格添加百分比检索形式。只搜数字仍为字面搜索。
- matches 列出同页不同出处。block 沿用原 OCR 从 0 开始的编号。Markdown 表格内 row 从首条数据行算 1，column 从左侧第一列算 1。label、heading、raw 保留行首、列头和原单元格。普通段落 excerpt 是便于定位的规范化片段，引用时回看原件。跨块短语可能仅有页级命中。
- related_tables 仅列授权范围内的相邻续表候选。需要英文编号标题、连续分段和相同列头。checks 列出明确同单位、末列标有 total、分项均为数字的行中可能的加总不一致。舍入和非加总口径也会触发，不能据此自动改数。提示与关联均为页级结果。
- 增补两类英文首页格式的机构、日期与署名提取，未识别时继续保留缺失状态。所有命中都需要核查，页级指标不能直接当作命中单元格的属性。
