"""Read-only GDAL inspection. Input: list of source manifests."""
from pathlib import Path
from .library_manager import _layers, _gdal_raster_info, _sha256, _resolve, _normalize_bbox


def inspect_sources(sources, target_epsg, bbox=None, metric=False, aligned=False):
    from osgeo import gdal, ogr, osr
    target = osr.SpatialReference()
    errors, warnings, rows = [], [], []
    if target.ImportFromEPSG(int(target_epsg)) or (metric and not target.IsProjected()):
        errors.append("目标 CRS 无效或度量分析未用平面投影")
    area = _normalize_bbox(bbox)
    grid = None
    if not sources:
        errors.append("缺少输入")
    for spec in sources:
        try:
            path = _resolve(spec["path"])
            name = path.name
            if path.suffix.lower() == ".gpkg":
                layers = _layers(path, ogr, osr)
                row = next(r for r in layers if r["layer_name"] == spec.get("layer_name"))
                ds = ogr.Open(str(path))
                layer = ds.GetLayerByName(row["layer_name"])
                fields = row["fields"]
                required = set(spec.get("required_fields", []))
                if not required.issubset(fields):
                    errors.append(name+": 缺字段 "+str(required-set(fields)))
                empty = invalid = duplicates = bad_text = 0
                nulls = dict.fromkeys(fields, 0)
                keys = set()
                for feature in layer:
                    geom = feature.GetGeometryRef()
                    if geom is None or geom.IsEmpty():
                        empty += 1
                    elif not geom.IsValid():
                        invalid += 1
                    for f in fields:
                        v = feature[f]
                        nulls[f] += v is None
                        bad_text += isinstance(v, str) and "\ufffd" in v
                    if spec.get("key"):
                        key = feature[spec["key"]]
                        duplicates += key in keys or key is None
                        keys.add(key)
                row.update(empty=empty, invalid=invalid, duplicate_or_null_keys=duplicates,
                           null_rates={f:n/max(1,row["feature_count"]) for f,n in nulls.items()},
                           replacement_chars=bad_text)
                if not row["feature_count"] or empty or invalid or duplicates or bad_text or any(nulls.get(f) for f in required):
                    errors.append(name+": 要素、几何、编码、主键或必填值异常")
            elif path.suffix.lower() in (".tif", ".tiff"):
                row = _gdal_raster_info(path, gdal, osr)
                ds = gdal.Open(str(path))
                row["nodata"] = [str(ds.GetRasterBand(i+1).GetNoDataValue()) for i in range(ds.RasterCount)]
                if "None" in row["nodata"]:
                    warnings.append(name+": 未声明 NoData")
                current = (row["epsg"], row.pop("_geotransform"), row["width"], row["height"])
                row.pop("_projection")
                if aligned and grid and current != grid:
                    errors.append(name+": 栅格网格不一致")
                grid = current
                if spec.get("max_pixel_size") and max(row["resolution"]) > spec["max_pixel_size"]:
                    errors.append(name+": 像元超过要求（原 CRS 单位）")
            else:
                raise ValueError("请先转换为 GPKG 或 GeoTIFF")
            ds = None
            box = _normalize_bbox(row["bbox_wgs84"])
            if not row["epsg"] or not box:
                errors.append(name+": CRS 或范围未知")
            elif area and (box[0]>area[2] or box[2]<area[0] or box[1]>area[3] or box[3]<area[1]):
                errors.append(name+": 与研究区不相交")
            elif area and spec.get("full_coverage") and not (box[0]<=area[0] and box[1]<=area[1] and box[2]>=area[2] and box[3]>=area[3]):
                errors.append(name+": 外包框未覆盖研究区")
            if row["epsg"] != int(target_epsg):
                warnings.append(name+": 分析前须统一投影")
            if spec.get("required_year") and spec.get("year") != spec["required_year"]:
                errors.append(name+": 年份不符")
            row.update(path=str(path), sha256=_sha256(path))
            rows.append(row)
        except Exception as exc:
            errors.append(f"{spec}: {type(exc).__name__}: {exc}")
    if rows and all(r["bbox_wgs84"] for r in rows):
        if any(max(r["bbox_wgs84"][i] for r in rows)>min(r["bbox_wgs84"][i+2] for r in rows) for i in (0,1)):
            errors.append("输入没有共同外包框")
    return dict(ok=not errors, errors=errors, warnings=warnings, datasets=rows, target_epsg=target_epsg)

