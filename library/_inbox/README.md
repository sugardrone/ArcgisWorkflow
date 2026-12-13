# 入库投递箱

将原始矢量或栅格数据放入本目录，然后从项目根目录运行：

```powershell
& 'D:\QGIS 3.44.16\bin\python-qgis-ltr.bat' -B -c "from scripts.library_manager import ingest_from_inbox; print(ingest_from_inbox())"
```

入库成功后，标准化副本写入 `library/vectors/` 或 `library/rasters/`，索引更新后原始文件移至 `library/_inbox/archive/`。失败的文件保留在投递箱并在返回结果中列出原因。大型或多文件 Shapefile 按同名配套扩展名白名单一并归档。

