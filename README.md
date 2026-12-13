# ArcgisWorkflow

基于 QGIS Desktop 与 QGIS MCP 的中文自动制图工作流，包含 A4 报告母版和 165 × 155 mm 学术站点图母版。执行规范见 [AGENTS.md](AGENTS.md)。

## 新环境初始化

使用 Windows、QGIS 3.44 LTR 及带 osgeo 的 QGIS Python。MCP 客户端和插件版本均为 0.16.0。以下 PowerShell 命令在仓库根目录执行：

```powershell
if (!(Test-Path library/index.yaml)) { Copy-Item library/index.example.yaml library/index.yaml }
New-Item -ItemType Directory -Force projects,raw_data,derived | Out-Null
```

本仓库不包含实际地理数据、订单、导出文件或本机索引。将有权使用的数据放入 `library/_inbox/`，通过 QGIS Python 串行调用 `scripts.library_manager.ingest_from_inbox()` 和 `validate_library()`，再复核元数据及默认样式。中国 POI GeoParquet 分层导入依赖 PyArrow 和 GDAL Parquet 驱动，仅支持脚本指定的字段结构和默认 CRS84。

## 制图

1. 查本地库，参照 [制图 Skill](skills/qgis-paper-map/SKILL.md) 生成规格确认单，等待确认。
2. 检查 MCP 连接，克隆只读母版到独立订单，完成预检、分析和布局调整。
3. 依次完成注记诊断、100 DPI 预览目检和双格式交付，保留复盘记录。报告版 300 DPI，学术版 600 DPI。

脚本入口见 [scripts](scripts/README.md)。在线底图配置仅使用环境变量占位符，请勿提交密钥或客户数据。
