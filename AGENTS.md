# 自然语言需求到 QGIS 自动制图：强制治理规范

本目录按“需求确认 → 工程隔离 → 分析 → 母版成图 → 双闭环质检 → 成品导出”执行。以下规则对所有制图任务强制生效。

## 连接就绪门

开始任何 QGIS 工程读写前，先调用 `qgis.ping` 与 `qgis.diagnose`。只有 `ping` 返回 pong、`diagnose.status` 为 `healthy` 且 `version_match` 为 `ok`（客户端与插件版本一致）时才继续；否则停止工程修改并先修复连接/版本问题。不得用配置文件内容代替运行时检查。

## 数据获取优先级：本地库优先、网络检索兜底

- 收到制图需求后，第一步先只读调用 `scripts/library_manager.py` 的 `query_library(...)`，检索 `library/index.yaml`；该查询先于规格确认单和任何网络检索。按关键词、分类、区域和可用 bbox 查询，并核实命中条目的文件、年份、分辨率、CRS 与样式实际存在且适用。
- 本地资源满足区域、年份、主题与分辨率要求时，直接在《制图规格确认单》中列出本地路径、图层名及 `default_qml`；禁止为同一需求重复下载。索引中的模板条目不代表实际数据，不能当作命中资源。
- 仅当本地库缺少对应区域、年份或专题数据时，才进行白名单定向搜集补充；记录来源、许可/使用限制、归属声明和获取日期，不进行无边界抓取。
- 每次任务中新下载或新处理出高质量基础数据时，制图完成后主动询问用户是否收入 `library/` 并更新索引；未经允许不擅自收录客户敏感或受限数据。

## 学术制图 Skill 路由（V3 已验收）

- 每次制图先按上节查库，再自动读取项目 Skill `skills/qgis-paper-map/SKILL.md` 与 `references/patterns.md`。论文插图、科研专题地图、站点分布图和多期对比默认调用 `$qgis-paper-map`，无需用户点名。原生 Skill 未显示时直接读上述文件。若明确要求报告风，沿用报告版，不硬套学术样式。
- 站点类另读该 Skill 的 `references/station-v3.md`，优先选 `templates/academic/academic_station.qgz`（MainLayout，165 × 155 mm）。只在克隆副本内使用；通过新版 clone_project 复制空库、相对路径指北针。确认单列明图种、版式、最终尺寸、详图需求、复用经验及例外。不得跳过确认和连接门。
- 浙江市界检索“浙江市界”，陆域与海岛检索“浙江海岸线”，使用各自 default_qml；地名锚点另核验。海岸线是省陆域面边缘，不是独立纯岸线。不得推定为历史岸线或法定界线。原始站点不可移位。期刊版不显示 DataSource，按 Skill 核对随图图注、数据署名与投稿审图要求；检查图例与站名映射。仅在确需时启用 DetailMap 和 InsetHeading，重新绑定唯一站号、独立范围与实际比例尺。两档诊断须比对必显名单，目视检查详图和边框。

## 1. 需求拆解确认网关

收到口语化客户需求后，严禁直接调用 MCP 修改工程。先输出结构化《制图规格确认单》，至少列出：

- 输入数据路径及数据类型；
- 目标投影坐标系及 EPSG 代码；
- 空间处理/栅格计算步骤与输出；
- 渲染字段、统计方法、分级方法、级数和配色方案；
- 拟用 `.qgz` 母版与 `.qml` 样式；
- 图面标题、副标题、数据来源、注记与图例要求；
- 项目目录、预览路径、成品路径及 DPI/格式。

标明未知项和假设，等待用户明确回复“确认”后才进入执行阶段。确认前只做只读检查与规格讨论。

## 2. 工程隔离与数据安全

- 母版 `templates/` 只读，严禁直接修改或覆盖。
- 每单先复制母版到 `projects/YYYYMMDD_项目名/`，创建该单独有的 `work.gpkg` 与 `exports/`，并通过 QGIS MCP `load_project` 切换到克隆副本；不得在母版或其他客户工程上操作。
- 所有矢量中间结果必须写入该订单的 `work.gpkg`（GeoPackage）；严禁生成 `.shp`。
- 面积、距离、缓冲区等度量运算前检查 CRS。地理坐标系不能直接进行平面度量；先统一投影到适合研究区的平面坐标系，例如合适带号的 CGCS2000 高斯-克吕格投影。EPSG:4547 是默认参数，不代表适用于所有区域；须按区域核验。
- 客户原始数据 `raw_data/` 保持不变。不得凭文件名猜测 CRS、字段含义或单位。

## 3. 栅格计算与异步防卡死

- 常规波段运算优先用 MCP 内置 `raster_calculator`，分区统计优先用 `zonal_statistics`。
- 大范围 DEM 裁剪、重分类、坡度/坡向或预计耗时的栅格算法，优先 `start_processing_job` 后用 `get_processing_job` 轮询；避免长时间同步调用导致超时或 QGIS 界面卡死。
- 记录输入栅格、波段、NoData、像元大小、输出 CRS、算法参数和输出路径；检查处理结果有效后再进入制图。

## 4. 母版注入优先

- 严禁使用 PyQGIS 从零创建指北针、比例尺、图框或经纬网；这些版式元素必须在母版打印布局中预先创建，任务中只调整现有元素属性。
- 新图层加载后优先 `apply_style_qml`；栅格优先 `set_raster_style`。
- 用 `execute_code` 导入 `scripts/` 中的封装函数，批量替换指定图层数据源、更新布局文字和范围。通过布局元素标准 ID 定位，不按屏幕坐标猜测。
- 对数据源替换、布局改动和导出均核对返回状态；异常时停止并修复，不继续导出。

## 5. 双闭环制图质检

每次成图必须按顺序完成：

1. 调用 `get_label_diagnostics` 检查注记重叠、遮挡和压盖；记录诊断结果并解决影响阅读的问题。
2. 先导出 100 DPI 预览 PNG，并实际查看图像。重点检查图例是否遮挡主图、要素是否溢出图框、标题/注记是否完整、中文标注是否清晰、比例尺与指北针是否可见。
3. 发现问题则调整克隆工程后重新运行注记诊断、重新导出并查看预览；不能跳过复检。
4. 只有预览通过后，才调用 export_delivery 同时导出 PNG/PDF（期刊版 600 DPI、矢量 PDF；既有报告版 300 DPI）；最后调用 `save_project` 保存克隆工程，并复核导出文件存在且非空。

## 标准布局元素 ID

母版布局元素统一使用下表 ID。更名需同步更新脚本和本规范。

| 元素 | 标准 ID | QGIS 元素 |
|---|---|---|
| 主图框 | `MainMapFrame` | 地图项 |
| 主标题 | `MapTitle` | 标签 |
| 副标题 | `MapSubtitle` | 标签 |
| 图例 | `MainLegend` | 图例项 |
| 比例尺 | `MainScaleBar` | 比例尺项，关联 `MainMapFrame` |
| 指北针 | `MainNorthArrow` | 图片/ SVG 项 |
| 数据来源 | `DataSource` | 标签 |

## 一、二期执行接口（强制）

- 连接：每次实际工程读写会话先取实时 ping 和 diagnose，将两份 JSON 传给 `scripts.quality_checker.check_connection`。当前锁定双端 0.16.0。禁止复用旧响应；失联立即停写，重连后重新检查。升级版本需同步维护检查器。
- 入库：使用带 osgeo 的 QGIS Python 串行运行 `ingest_from_inbox`，再运行 `validate_library`。按图层选用多层 GPKG；复核 review_required、区域、年份、类别、许可、字段和样式。检查 errors 和 warnings，异常先核实原件、归档与索引，不得强制覆盖。遗留锁需核实 PID 与写入状态后人工处理。
- 克隆：导入 `from scripts import quality_checker as qc`。只在确认后 load_project 打开订单副本，核对相对资源、图层、图例绑定及版式。单订单禁止并行写入。预览放 previews/，成品放 exports/，文件按轮次命名，禁止覆盖。
- 数据预检：先将非标准格式无损转为订单 GPKG/GeoTIFF，再运行 `qc.start(layout, specification, sources, bbox=范围, metric=是否度量, aligned=是否逐像元运算)`。规格含 confirmed=true、target_epsg 和完整确认单；sources 每项含 path，矢量须指定 layer_name，可选 required_fields、key、year、required_year、max_pixel_size（原 CRS 单位）、full_coverage。bbox 为 WGS84。检查 preflight.json，只有 preflight 状态可继续。外包框非真实有效覆盖；另核实投影适用带、NoData 空洞、来源年份与警告。重投影和对齐后复检。大数据在独立 QGIS Python 进程预检，勿阻塞界面。
- 记录：分析步骤完成后核实输出并保存副本，调用 `qc.checkpoint(layout, algorithm, parameters, outputs)`，outputs 为订单内实际文件绝对路径列表。处理日志保留算法、图层、参数及结果。中断后重新过连接门并 load_project 同一副本，调用 `qc.resume(layout)` 校验状态与哈希。仅从最近有效阶段人工续作，不自动重放未完成算法；输入、规格不符重新预检，布局或工程变化重新诊断。
- 成图：母版注入后先保存副本，调用真实 get_label_diagnostics，记录结果并核对后调用 `qc.diagnostics(layout, evidence, passed, processing)`。不得以示例、空值或模拟结果代替。只通过 scripts.cartography_engine.export_layout 出图，不得绕过状态检查。先出 100 DPI PNG 并实际查看，再调用 `qc.review(layout, checks, note)`；checks 的 legend、extent、labels、title、scale、north 六项须逐项据实填写布尔值，note 写明所见。失败则修正、保存、重新诊断并另名预览。
- 仅 approved 或同一轮 exported 可出正式 PNG/PDF；以母版 arcgisworkflow/delivery_dpi 为准，学术母版为 600，旧报告版默认 300。先复核文件和 task_state.json，再 save_project；保存导致哈希变化时须复检，不手改状态。记录文件包括 specification.yaml、data_sources.json、preflight.json、processing_log.json、task_state.json、quality_report.json。测试夹具不得作为客户验收证据。

## 每单复盘（所有图种）

每次使用统一导出入口生成正式成品，即由 quality_checker.exported 调用 scripts/order_review.py，校验预览、成品哈希及六项检查后生成订单内 retrospective-预览哈希.md。同一轮 PNG/PDF 合并更新；不同预览独立保留。交付前检查记录与实际文件；失败时不得宣称已复盘，修复后运行 `python -B skills/qgis-paper-map/scripts/reflect.py "projects/订单目录" --record` 补录。不手改状态。

对照首轮与验收预览，另写不覆盖的 feedback-vN.md，记录问题、改动、证据、用户意见（未知标待反馈）、适用条件和反例。收反馈后追加新版本；下次同类任务读取已批准经验。技术通过不等于用户认可。仅在用户授权后将可复用规则匿名化写入 Skill，先验证再同步项目发现目录，不自动改母版或收录客户数据。

## 标准工作顺序

`本地检索 → Skill 选型与经验回看 → 规格确认 → 连接门 → 克隆并加载 → 数据预检 → 分析与断点记录 → 母版注入并保存 → 注记诊断 → 100 DPI 视觉复核 → 修正复检 → 按母版 DPI 双格式导出及自动复盘 → 保存与文件复核 → 对比预览与反馈登记 → 询问是否收录新基础数据`。

