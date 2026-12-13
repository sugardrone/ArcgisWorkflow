# PyQGIS 工具模块

存放可由 QGIS MCP `execute_code` 导入调用的通用工具。当前模块提供订单工程克隆、GeoPackage 初始化、矢量重投影、母版图层数据源替换、布局文本更新和 PNG/PDF 导出。函数在 QGIS Python 环境中运行；模块采用延迟导入 PyQGIS，因此可在普通 Python 中进行语法检查。调用示例：

```python
import sys
sys.path.insert(0, r"E:\ArcgisWorkflow\scripts")
import workspace_utils, cartography_engine
```

相对路径以 `E:\ArcgisWorkflow` 为基准解析，不依赖 QGIS 进程当前目录。中间矢量数据统一写入订单目录 `work.gpkg`；导出目录按订单隔离。函数异常会记录堆栈并抛出带上下文的异常，调用方应处理失败，不得将失败当作成功继续出图。
