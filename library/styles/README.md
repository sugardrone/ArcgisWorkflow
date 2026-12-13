# 图层样式

存放与资源库数据配套的 QGIS `.qml` 样式。索引的 `default_qml` 使用相对路径指向样式；样式应通过对应图层字段验证后再关联，勿仅因文件名相似而绑定。
# 期刊站点图样式
- academic_station_165.qml：宋体 9 pt 加粗、白色 0.8 mm 光晕；station 字段参与站名表达式。
- academic_city_165.qml：宋体常规 9 pt、#666666；市名字段为 name。
- zhejiang_coast_v3.qml、zhejiang_divisions_v3.qml：原有研究区底色与市界线样式，继续使用。
字号按最终物理尺寸校验。加载通用 QML 后，在订单副本中复核字段及标签偏移，不覆盖历史成品配置。
