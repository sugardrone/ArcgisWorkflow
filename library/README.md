# GIS 本地资源库

`library/` 保存可复用的本地 GIS 基础数据、配套样式、待入库原始文件及语义索引。制图需求的数据选择先运行 `scripts/library_manager.py` 的 `query_library`；只有本地资源不满足要求时才转向白名单数据源。

- `vectors/`：标准化 GeoPackage 矢量。
- `rasters/`：GeoTIFF 栅格，入库时生成内部金字塔。
- `styles/`：数据配套 QGIS `.qml` 样式。
- `_inbox/`：新收集数据的临时投递目录；成功处理后原件归档到 `_inbox/archive/`。
- `index.yaml`：语义检索索引。当前文件采用 JSON 语法（JSON 是 YAML 1.2 的子集），便于无 PyYAML 的标准 Python 读取；示例 `template: true` 条目仅说明字段，不代表可用数据。
- `basemaps.yaml`：在线 XYZ/WMTS 服务模板；凭据仅使用环境变量占位符，不要把真实 token/key 写入仓库。

本机标准 Python 未安装 GDAL/PyQGIS 时，查询和基础校验仍可用；真实数据入库需在装有 GDAL Python bindings 或 QGIS Python 环境中运行。
