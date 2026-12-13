"""Local GIS library search, ingestion, and validation helpers.

The module has no hard dependency on PyYAML, GDAL, or QGIS at import time.
Index reads use PyYAML when installed and otherwise accept JSON-compatible
YAML (the repository's default format). GIS backends are imported lazily.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
from contextlib import closing
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Iterable


WORKSPACE_ROOT = Path(__file__).resolve().parents[1]
VECTOR_EXTENSIONS = {".gpkg", ".shp", ".geojson", ".json", ".gml", ".kml", ".fgb", ".parquet"}
RASTER_EXTENSIONS = {".tif", ".tiff", ".img", ".vrt", ".jp2", ".asc"}
_CATEGORY_WORDS = {
    "admin": ("admin", "boundary", "border", "行政", "边界", "区划", "省", "市", "县"),
    "dem": ("dem", "elevation", "height", "terrain", "高程", "海拔", "地形"),
    "landcover": ("landcover", "land_cover", "lulc", "土地覆盖", "土地利用", "地类"),
    "hydro": ("hydro", "river", "water", "lake", "水系", "河流", "湖泊", "水域"),
    "transport": ("transport", "road", "rail", "交通", "道路", "铁路"),
}


class LibraryError(RuntimeError):
    """Raised for invalid library metadata or unavailable GIS functionality."""


def _resolve(path: str | os.PathLike[str]) -> Path:
    candidate = Path(path).expanduser()
    return candidate.resolve() if candidate.is_absolute() else (WORKSPACE_ROOT / candidate).resolve()


def _load_index(index_path: str | os.PathLike[str]) -> dict[str, Any]:
    path = _resolve(index_path)
    if not path.is_file():
        raise LibraryError(f"Index file does not exist: {path}")
    raw = path.read_text(encoding="utf-8-sig")
    try:
        import yaml  # type: ignore
    except ImportError:
        yaml = None
    try:
        value = yaml.safe_load(raw) if yaml else json.loads(raw)
    except Exception as exc:
        hint = "Install PyYAML or keep index.yaml in JSON-compatible YAML format." if yaml is None else ""
        raise LibraryError(f"Cannot parse index {path}: {exc}. {hint}".strip()) from exc
    if not isinstance(value, dict) or not isinstance(value.get("entries"), list):
        raise LibraryError(f"Index must be a mapping containing an entries list: {path}")
    return value


def _write_index(index_path: str | os.PathLike[str], value: dict[str, Any]) -> None:
    path = _resolve(index_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _norm_tokens(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value.casefold()]
    if isinstance(value, Iterable):
        return [str(item).casefold() for item in value if item is not None]
    return [str(value).casefold()]


def _normalize_bbox(bbox: Any) -> tuple[float, float, float, float] | None:
    if bbox is None:
        return None
    if isinstance(bbox, dict):
        keys = ("minx", "miny", "maxx", "maxy")
        try:
            values = tuple(float(bbox[key]) for key in keys)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("bbox mapping must contain minx, miny, maxx, maxy") from exc
    else:
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            raise ValueError("bbox must be [minx, miny, maxx, maxy] in EPSG:4326")
        try:
            values = tuple(float(item) for item in bbox)
        except (TypeError, ValueError) as exc:
            raise ValueError("bbox values must be numeric") from exc
    minx, miny, maxx, maxy = values
    if minx > maxx or miny > maxy:
        raise ValueError("bbox minimum coordinates must not exceed maximum coordinates")
    return values


def _bbox_intersects(left: Any, right: tuple[float, float, float, float]) -> bool:
    try:
        box = _normalize_bbox(left)
    except ValueError:
        return False
    if box is None:
        return False
    return box[0] <= right[2] and box[2] >= right[0] and box[1] <= right[3] and box[3] >= right[1]


def query_library(
    keyword: str | None = None,
    category: str | None = None,
    region: str | Iterable[str] | None = None,
    bbox: Any = None,
    index_path: str = "library/index.yaml",
) -> list[dict[str, Any]]:
    """Return ranked, non-template local resource entries matching filters.

    ``bbox`` is always interpreted as WGS84 [min_lon, min_lat, max_lon, max_lat].
    Existing but unavailable entries are returned with ``available=False`` so
    callers can diagnose stale registrations; callers should only select an
    available row for a map specification.
    """
    index = _load_index(index_path)
    query = (keyword or "").strip().casefold()
    wanted_category = (category or "").strip().casefold()
    wanted_regions = set(_norm_tokens(region))
    wanted_bbox = _normalize_bbox(bbox)
    results: list[dict[str, Any]] = []
    for entry in index["entries"]:
        if not isinstance(entry, dict) or entry.get("template") is True or entry.get("enabled", True) is False:
            continue
        if entry.get("resource_type", "local") == "online_basemap":
            continue
        if wanted_category and str(entry.get("category", "")).casefold() != wanted_category:
            continue
        regions = set(_norm_tokens(entry.get("regions", [])))
        if wanted_regions and not wanted_regions.intersection(regions):
            continue
        if wanted_bbox is not None and not _bbox_intersects(entry.get("bbox_wgs84"), wanted_bbox):
            continue

        name = str(entry.get("name", ""))
        aliases = [str(value) for value in entry.get("aliases", [])] if isinstance(entry.get("aliases", []), list) else []
        notes = str(entry.get("notes", ""))
        score = 0
        reasons: list[str] = []
        if query:
            name_fold = name.casefold()
            alias_folds = [item.casefold() for item in aliases]
            searchable_notes = notes.casefold()
            if query == name_fold:
                score += 120
                reasons.append("exact name")
            elif query in name_fold:
                score += 80
                reasons.append("name contains keyword")
            elif query in alias_folds:
                score += 100
                reasons.append("exact alias")
            elif any(query in item for item in alias_folds):
                score += 60
                reasons.append("alias contains keyword")
            elif query in searchable_notes:
                score += 20
                reasons.append("notes contain keyword")
            else:
                continue

        rel_path = entry.get("path")
        abs_path = _resolve(rel_path) if rel_path else None
        qml_path = entry.get("default_qml")
        abs_qml = _resolve(qml_path) if qml_path else None
        available = bool(abs_path and abs_path.is_file())
        style_available = bool(abs_qml and abs_qml.is_file())
        if available:
            score += 10
            reasons.append("file exists")
        results.append({
            "id": entry.get("id"),
            "name": name,
            "category": entry.get("category"),
            "resource_type": entry.get("resource_type"),
            "path": rel_path,
            "file_path": str(abs_path) if abs_path else None,
            "layer_name": entry.get("layer_name"),
            "epsg": entry.get("epsg"),
            "resolution": entry.get("resolution"),
            "resolution_units": entry.get("resolution_units"),
            "default_qml": qml_path,
            "qml_path": str(abs_qml) if abs_qml else None,
            "qml_available": style_available if qml_path else None,
            "bbox_wgs84": entry.get("bbox_wgs84"),
            "regions": entry.get("regions", []),
            "year": entry.get("year"),
            "notes": notes,
            "available": available,
            "review_required": entry.get("review_required", False),
            "match_score": score,
            "match_reasons": reasons,
        })
    return sorted(results, key=lambda row: (-row["match_score"], str(row.get("name", "")).casefold()))


def _import_gdal() -> tuple[Any, Any, Any] | None:
    try:
        from osgeo import gdal, ogr, osr  # type: ignore
        return gdal, ogr, osr
    except Exception:
        return None


def _import_qgis() -> dict[str, Any] | None:
    try:
        from qgis.core import (  # type: ignore
            QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsProject,
            QgsRaster, QgsRasterLayer, QgsRasterPipe, QgsRasterFileWriter,
            QgsVectorFileWriter, QgsVectorLayer,
        )
        return locals()
    except Exception:
        return None


def _epsg_from_srs(srs: Any) -> int | None:
    if srs is None:
        return None
    try:
        srs.AutoIdentifyEPSG()
    except Exception:
        pass
    try:
        authority = srs.GetAuthorityName(None)
        code = srs.GetAuthorityCode(None)
        if not code:
            for node in ("PROJCS", "GEOGCS", "PROJCRS", "GEOGCRS"):
                code = srs.GetAuthorityCode(node)
                authority = srs.GetAuthorityName(node)
                if code:
                    break
        if code and (not authority or authority.upper() == "EPSG"):
            return int(code)
    except Exception:
        return None
    return None


def _transform_bbox_osr(extent: tuple[float, float, float, float], source_srs: Any, osr: Any) -> list[float] | None:
    if source_srs is None:
        return None
    try:
        src = source_srs.Clone()
        dst = osr.SpatialReference()
        if dst.ImportFromEPSG(4326) != 0:
            return None
        if hasattr(src, "SetAxisMappingStrategy") and hasattr(osr, "OAMS_TRADITIONAL_GIS_ORDER"):
            src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        transform = osr.CoordinateTransformation(src, dst)
        minx, miny, maxx, maxy = extent
        if hasattr(transform, "TransformBounds"):
            values = transform.TransformBounds(minx, miny, maxx, maxy, 21)
            return [float(values[0]), float(values[1]), float(values[2]), float(values[3])]
        points = [transform.TransformPoint(x, y) for x, y in ((minx, miny), (minx, maxy), (maxx, miny), (maxx, maxy))]
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        return [min(xs), min(ys), max(xs), max(ys)]
    except Exception:
        return None


def _ogr_layer(dataset: Any, index: int) -> Any:
    getter = getattr(dataset, "GetLayerByIndex", None) or getattr(dataset, "GetLayer", None)
    return getter(index) if getter else None


def _layers(path, ogr, osr):
    ds = ogr.Open(str(path), 0)
    if not ds:
        raise LibraryError("无法回读矢量数据")
    rows = []
    for i in range(ds.GetLayerCount()):
        layer = _ogr_layer(ds, i)
        crs = layer.GetSpatialRef()
        n = layer.GetFeatureCount(1)
        spatial = layer.GetGeomType() != ogr.wkbNone
        env = layer.GetExtent(True) if spatial and n else None
        box = [env[0], env[2], env[1], env[3]] if env else None
        rows.append(dict(layer_name=layer.GetName(), feature_count=n,
                         fields=[f.GetName() for f in layer.schema],
                         geometry_type=ogr.GeometryTypeToName(layer.GetGeomType()),
                         epsg=_epsg_from_srs(crs), bbox_native=box,
                         bbox_wgs84=_transform_bbox_osr(box, crs, osr) if box else None))
    return rows


def _safe_layer_name(name: str, used: set[str]) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", name, flags=re.UNICODE).strip("_") or "layer"
    base = cleaned[:55]
    candidate = base
    serial = 2
    while candidate.casefold() in used:
        suffix = f"_{serial}"
        candidate = base[: 63 - len(suffix)] + suffix
        serial += 1
    used.add(candidate.casefold())
    return candidate


def _write_vector_gdal(source: Path, target: Path, ogr: Any) -> dict[str, Any]:
    src_ds = ogr.Open(str(source), 0)
    if src_ds is None:
        raise LibraryError(f"GDAL/OGR cannot reopen vector: {source}")
    driver = ogr.GetDriverByName("GPKG")
    if driver is None:
        src_ds = None
        raise LibraryError("GDAL/OGR GeoPackage driver is unavailable")
    out_ds = driver.CreateDataSource(str(target))
    if out_ds is None:
        src_ds = None
        raise LibraryError(f"Could not create GeoPackage: {target}")
    used: set[str] = set()
    written: list[str] = []
    count = 0
    try:
        for i in range(src_ds.GetLayerCount()):
            layer = _ogr_layer(src_ds, i)
            if layer is None:
                continue
            name = _safe_layer_name(layer.GetName(), used)
            copied = out_ds.CopyLayer(layer, name, options=["SPATIAL_INDEX=YES"])
            if copied is None:
                raise LibraryError(f"Could not copy vector layer {layer.GetName()} into GeoPackage")
            written.append(name)
            try:
                count += max(0, int(copied.GetFeatureCount(1)))
            except Exception:
                pass
        if not written:
            raise LibraryError("No vector layers were copied to GeoPackage")
    finally:
        out_ds = None
        src_ds = None
    return {"layer_names": written, "layer_name": written[0], "feature_count": count}


def _gdal_raster_info(source: Path, gdal: Any, osr: Any) -> dict[str, Any]:
    ds = gdal.Open(str(source), gdal.GA_ReadOnly)
    if ds is None:
        raise LibraryError(f"GDAL cannot open raster: {source}")
    try:
        bands = int(ds.RasterCount)
        if bands < 1:
            raise LibraryError(f"Raster has no bands: {source}")
        try:
            gt = ds.GetGeoTransform(can_return_null=True)
        except TypeError:
            gt = ds.GetGeoTransform()
        projection = ds.GetProjectionRef() or ""
        srs = None
        if projection:
            srs = osr.SpatialReference()
            if srs.ImportFromWkt(projection) != 0:
                srs = None
        bbox_native = None
        bbox_wgs84 = None
        resolution = None
        if gt:
            width, height = ds.RasterXSize, ds.RasterYSize
            points = [(0, 0), (width, 0), (0, height), (width, height)]
            coords = [(gt[0] + x * gt[1] + y * gt[2], gt[3] + x * gt[4] + y * gt[5]) for x, y in points]
            xs, ys = [p[0] for p in coords], [p[1] for p in coords]
            bbox_native = [min(xs), min(ys), max(xs), max(ys)]
            bbox_wgs84 = _transform_bbox_osr(tuple(bbox_native), srs, osr)
            resolution = [(gt[1]**2+gt[4]**2)**0.5, (gt[2]**2+gt[5]**2)**0.5]
        return {"bands": bands, "width": int(ds.RasterXSize), "height": int(ds.RasterYSize),
                "epsg": _epsg_from_srs(srs), "bbox_native": bbox_native,
                "bbox_wgs84": bbox_wgs84, "resolution": resolution,
                "resolution_units": "CRS units per pixel" if resolution else None,
                "_geotransform": tuple(gt) if gt else None, "_projection": projection}
    finally:
        ds = None


def _write_raster_gdal(source: Path, target: Path, gdal: Any) -> list[int]:
    opts = ["TILED=YES", "COMPRESS=DEFLATE", "BIGTIFF=IF_SAFER"]
    out = gdal.Translate(str(target), str(source), format="GTiff", creationOptions=opts)
    if out is None:
        raise LibraryError(f"GDAL could not convert raster to GeoTIFF: {source}")
    out.FlushCache()
    factors = [factor for factor in (2, 4, 8, 16, 32) if out.RasterXSize // factor >= 1 and out.RasterYSize // factor >= 1]
    if factors:
        result = out.BuildOverviews("NEAREST", factors, options=["COMPRESS_OVERVIEW=DEFLATE"])
        if result not in (None, 0):
            out = None
            raise LibraryError(f"GDAL BuildOverviews failed with code {result}: {source}")
    out.FlushCache()
    out = None
    return factors


def _slug(value: str) -> str:
    text = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", value, flags=re.UNICODE).strip("_- ").lower()
    return (text[:60] or "resource")


def _category_for(name: str) -> tuple[str, bool]:
    lowered = name.casefold()
    for category, words in _CATEGORY_WORDS.items():
        if any(word.casefold() in lowered for word in words):
            return category, True
    return "other", False


def _year_for(name: str) -> int | None:
    match = re.search(r"(?<!\d)(?:19|20)\d{2}(?!\d)", name)
    return int(match.group(0)) if match else None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _bundle(source):
    ext = source.suffix.lower()
    stem = source.stem.casefold()
    extras = {".shp": ".dbf .shx .prj .cpg .qix .sbn .sbx .shp.xml",
              ".tif": ".tfw .tif.aux.xml .tif.ovr .tif.msk",
              ".tiff": ".tfw .tiff.aux.xml .tiff.ovr .tiff.msk",
              ".asc": ".prj", ".img": ".ige .img.aux.xml"}
    names = {stem + x for x in extras.get(ext, "").split()}
    return [source] + sorted((p for p in source.parent.iterdir()
                               if p.name.casefold() in names and p.is_file()), key=lambda p:p.name.casefold())


def _digest(source):
    h = hashlib.sha256()
    for p in _bundle(source):
        if p.is_symlink():
            raise LibraryError("拒绝链接文件")
        h.update(p.name.casefold().encode() + b"|" + _sha256(p).encode())
    return h.hexdigest()


def _archive_files(source, inbox, archive_root, resource_id):
    archive_root.mkdir(exist_ok=True)
    folder = archive_root / (resource_id+"_"+_dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    folder.mkdir()
    moved = []
    try:
        for p in _bundle(source):
            target = folder / p.name
            p.rename(target)
            moved.append(target)
    except Exception:
        for target in reversed(moved):
            target.rename(inbox / target.name)
        raise
    return list(map(str, moved))


def _split_poi(source, stage, ogr):
    """Only accept the CHN POI schema; never infer CRS for ordinary Parquet."""
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    from contextlib import ExitStack

    pf = pq.ParquetFile(source)
    schema = pf.schema_arrow
    geo = json.loads(schema.metadata[b"geo"])
    col = geo["columns"]["geom"]
    kinds = {1: "Point", 2: "LineString", 3: "Polygon", 6: "MultiPolygon", 7: "GeometryCollection"}
    if (geo["primary_column"] != "geom" or col["encoding"] != "WKB" or
            "crs" in col or set(geo["columns"]) != {"geom"} or
            not {"id", "name_zh", "amenity", "shop", "tourism", "adm0_pcode"} <= set(schema.names)
            or schema.field("bbox").type != pa.struct([(k, pa.float64()) for k in ("xmin","ymin","xmax","ymax")])
            or any(f.type != pa.string() for f in schema if f.name not in ("geom", "bbox"))):
        raise LibraryError("仅支持默认 CRS84 的中国 POI GeoParquet 结构")
    writers, counts = {}, {}
    offset = 0
    with tempfile.TemporaryDirectory(dir=stage.parent) as tmp:
        with ExitStack() as stack:
            for batch in pf.iter_batches(32768):
                table = pa.Table.from_batches([batch]).flatten()
                if pc.sum(pc.equal(table["adm0_pcode"], "CHN")).as_py() != len(table):
                    raise LibraryError("存在非 CHN 或缺失区域")
                table = table.append_column("source_row", pa.array(range(offset+1, offset+len(table)+1)))
                offset += len(table)
                headers = pc.binary_slice(table["geom"], 0, 5)
                for head in pc.unique(headers).to_pylist():
                    if not head or len(head) != 5 or head[0] not in (0,1):
                        raise LibraryError("空或无效 WKB")
                    kind = kinds[int.from_bytes(head[1:], "little" if head[0] else "big")]
                    part = table.filter(pc.equal(headers, head))
                    meta = dict(col, geometry_types=[kind])
                    for key in ("bbox", "covering"):
                        meta.pop(key, None)
                    part = part.replace_schema_metadata({b"geo": json.dumps(dict(geo, columns={"geom":meta})).encode()})
                    if kind not in writers:
                        writers[kind] = stack.enter_context(pq.ParquetWriter(Path(tmp)/(kind+".parquet"), part.schema))
                    writers[kind].write_table(part)
                    counts[kind] = counts.get(kind, 0) + len(part)
        if not counts or sum(counts.values()) != pf.metadata.num_rows:
            raise LibraryError("GeoParquet 分层计数异常")
        pf.close()
        dst = ogr.GetDriverByName("GPKG").CreateDataSource(str(stage))
        try:
            for kind in counts:
                src = ogr.Open(str(Path(tmp)/(kind+".parquet")))
                out = dst.CopyLayer(src.GetLayer(0), "poi_"+kind.lower(), options=["SPATIAL_INDEX=YES"])
                if out is None or len(out.schema) != table.num_columns-1:
                    raise LibraryError("POI 属性复制异常")
                out = src = None
        finally:
            out = src = dst = None
    return [{"feature_count": n} for n in counts.values()]


def _process_one(source, index_path, index, backend):
    if source.suffix.lower() == ".gpkg" and any(Path(str(source)+x).exists() for x in ("-wal","-journal")):
        raise LibraryError("请关闭正在写入的 GeoPackage 后重试")
    digest = _digest(source)
    resource_id = f"{_slug(source.stem)}-{digest[:16]}"
    existing = [r for r in index["entries"] if r.get("dataset_id") == resource_id]
    if existing:
        f = _resolve(existing[0]["path"])
        if not f.is_file() or existing[0]["sha256"] != digest or _sha256(f) != existing[0]["output_sha256"]:
            raise LibraryError("已有记录对应文件缺失或变动，原件保留待核验")
        return dict(status="duplicate", id=resource_id, name=source.name, existing_path=str(f), digest=digest)

    is_vector = source.suffix.casefold() in VECTOR_EXTENSIONS
    category, category_confident = _category_for(source.stem)
    year = _year_for(source.stem)
    root = _resolve(index_path).parent
    target_dir = root / ("vectors" if is_vector else "rasters")
    target_dir.mkdir(parents=True, exist_ok=True)
    final_path = target_dir / (resource_id + (".gpkg" if is_vector else ".tif"))
    fd, temp_name = tempfile.mkstemp(prefix=f".{resource_id}.", suffix=(".gpkg" if is_vector else ".tif"), dir=str(target_dir))
    os.close(fd)
    stage = Path(temp_name)
    stage.unlink(missing_ok=True)  # GDAL/QGIS drivers expect to create the output themselves.
    try:
        gdal, ogr, osr = backend["gdal"]
        if final_path.exists():
            raise LibraryError("目标文件已经存在，拒绝覆盖")
        if is_vector:
            if source.suffix.lower() == ".parquet":
                original = _split_poi(source, stage, ogr)
            else:
                original = _layers(source, ogr, osr)
                _write_vector_gdal(source, stage, ogr)
            layers = _layers(stage, ogr, osr)
            if not layers or [r["feature_count"] for r in layers] != [r["feature_count"] for r in original]:
                raise LibraryError("图层或要素数不一致")
            with closing(sqlite3.connect(stage)) as db:
                for table, col in db.execute("SELECT table_name,column_name FROM gpkg_geometry_columns"):
                    if not db.execute("SELECT 1 FROM sqlite_master WHERE name=?", ("rtree_"+table+"_"+col,)).fetchone():
                        raise LibraryError("缺少空间索引: "+table)
            info, overviews = layers[0], None
        else:
            overviews = _write_raster_gdal(source, stage, gdal)
            info = _gdal_raster_info(stage, gdal, osr)
            ds = gdal.Open(str(stage))
            if ds.GetRasterBand(1).GetOverviewCount() < len(overviews) or Path(str(stage)+".ovr").exists():
                raise LibraryError("内部金字塔校验失败")
            ds = None
            layers = [{}]
        if _digest(source) != digest:
            raise LibraryError("处理期间源文件发生变化")
        rel_path = final_path.relative_to(WORKSPACE_ROOT).as_posix() if final_path.is_relative_to(WORKSPACE_ROOT) else str(final_path)
        default_qml_path = root / "styles" / (resource_id+".qml")
        entry = {
            "id": resource_id,
            "name": source.stem,
            "aliases": [],
            "category": category,
            "resource_type": "local_vector" if is_vector else "local_raster",
            "geometry_type": info.get("geometry_type") if is_vector else None,
            "path": rel_path,
            "layer_name": info.get("layer_name"),
            "layer_names": [r["layer_name"] for r in layers] if is_vector else [],
            "epsg": info.get("epsg"),
            "resolution": info.get("resolution"),
            "resolution_units": info.get("resolution_units"),
            "bbox_wgs84": info.get("bbox_wgs84"),
            "bbox_native": info.get("bbox_native"),
            "regions": [],
            "year": year,
            "default_qml": os.path.relpath(default_qml_path, WORKSPACE_ROOT).replace(chr(92), "/") if default_qml_path.is_file() else None,
            "notes": "自动入库；区域标签需人工补充。" + (" 分类为 other，请人工复核。" if not category_confident else "") + (" EPSG 未能从数据元信息中识别，请核验 CRS。" if info.get("epsg") is None else ""),
            "template": False,
            "enabled": True,
            "feature_count": info.get("feature_count") if is_vector else None,
            "bands": info.get("bands") if not is_vector else None,
            "width": info.get("width") if not is_vector else None,
            "height": info.get("height") if not is_vector else None,
            "overview_factors": overviews,
            "source_name": source.name,
            "sha256": digest,
            "ingested_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        }
        entry.update(dataset_id=resource_id, output_sha256=_sha256(stage), review_required=True)
        rows = []
        for i, layer in enumerate(layers):
            row = {**entry, **layer}
            if len(layers)>1:
                row.update(id=f"{resource_id}-{i}", name=source.stem+" / "+layer["layer_name"])
                row["category"] = _category_for(layer["layer_name"])[0]
                row["default_qml"] = None
            if source.suffix.lower() == ".parquet":
                if row["epsg"] != 4326:
                    raise LibraryError("POI CRS 复核失败")
                row.update(category="poi", aliases=["中国POI", "中国兴趣点", "兴趣点", "POI"],
                           regions=["中国", "全国", "CHN"], year=None, license=None,
                           notes="用户提供；来源、年份和许可待核实。source_row 为原始行号（从1起），id 不唯一；bbox 展开为四列。")
            rows.append(row)
        final_path.parent.mkdir(exist_ok=True)
        stage.rename(final_path)
        try:
            _write_index(index_path, {**index, "entries": index["entries"] + rows})
        except Exception:
            final_path.unlink()
            raise
        index["entries"].extend(rows)
        return dict(status="ingested", id=resource_id, name=source.name, path=rel_path,
                    layers=len(rows), digest=digest, overview_factors=overviews)
    except Exception:
        try:
            stage.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def ingest_from_inbox(inbox_dir="library/_inbox", index_path="library/index.yaml"):
    lock = _resolve(index_path).with_suffix(".ingest.lock")
    try:
        with lock.open("x") as f:
            f.write(str(os.getpid()))
    except FileExistsError:
        return {"ok": False, "errors": ["入库锁已存在，请核实进程: "+str(lock)]}
    try:
        return _ingest(inbox_dir, index_path)
    finally:
        lock.unlink(missing_ok=True)


def _ingest(
    inbox_dir: str = "library/_inbox",
    index_path: str = "library/index.yaml",
) -> dict[str, Any]:
    """Normalize supported files in the inbox and archive originals on success.

    Failed or unsupported files are never deleted. GDAL is preferred; when it
    is unavailable, use QGIS Python with bundled osgeo.
    """
    inbox = _resolve(inbox_dir)
    if not inbox.is_dir():
        return {"ok": False, "processed": [], "skipped": [], "errors": [f"Inbox does not exist: {inbox}"]}
    try:
        index = _load_index(index_path)
    except Exception as exc:
        return {"ok": False, "processed": [], "skipped": [], "errors": [str(exc)]}
    supported = VECTOR_EXTENSIONS | RASTER_EXTENSIONS
    files = sorted((p for p in inbox.iterdir() if p.is_file() and p.suffix.casefold() in supported), key=lambda p: p.name.casefold())
    if not files:
        return {"ok": True, "processed": [], "skipped": [], "errors": [], "inbox": str(inbox),
                "archive_dir": None, "backend": None, "index_path": str(_resolve(index_path))}
    gdal = _import_gdal()
    qgis = None if gdal else _import_qgis()
    if not gdal:
        return {"ok": False, "processed": [], "skipped": [],
                "errors": ["No GIS backend available: install GDAL Python bindings or run this function inside QGIS Python. Inbox files were left untouched."]}
    backend = {"gdal": gdal, "qgis": qgis}
    processed: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    archive_root = inbox / "archive"
    for source in files:
        try:
            result = _process_one(source, index_path, index, backend)
            if _digest(source) != result["digest"]:
                raise LibraryError("归档前文件变化，保留原件")
            if result["status"] == "duplicate":
                try:
                    result["archived"] = _archive_files(source, inbox, archive_root, result["id"])
                except Exception as exc:
                    warnings.append({"file": source.name, "warning": f"duplicate archive failed: {exc}"})
                skipped.append(result)
            else:
                try:
                    result["archived"] = _archive_files(source, inbox, archive_root, result["id"])
                except Exception as exc:
                    result["archived"] = []
                    warnings.append({"file": source.name, "warning": f"ingest succeeded but source archive failed: {exc}"})
                processed.append(result)
        except Exception as exc:
            errors.append({"file": source.name, "error": f"{type(exc).__name__}: {exc}"})
    return {"ok": not errors, "processed": processed, "skipped": skipped, "errors": errors,
            "warnings": warnings,
            "inbox": str(inbox), "archive_dir": str(archive_root) if archive_root.exists() else None,
            "backend": "GDAL/OGR" if gdal else "PyQGIS", "index_path": str(_resolve(index_path))}


def _is_geopackage(path: Path) -> tuple[bool, str | None]:
    try:
        with path.open("rb") as stream:
            header = stream.read(16)
        if not header.startswith(b"SQLite format 3\x00"):
            return False, "missing SQLite/GeoPackage header"
        uri = f"file:{path.as_posix()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
            check = db.execute("PRAGMA integrity_check").fetchone()
            if not check or check[0] != "ok":
                return False, f"SQLite integrity_check: {check[0] if check else 'no result'}"
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "gpkg_contents" not in tables or "gpkg_spatial_ref_sys" not in tables:
                return False, "missing GeoPackage core tables"
        return True, None
    except Exception as exc:
        return False, str(exc)


def _is_tiff(path: Path) -> tuple[bool, str | None]:
    try:
        with path.open("rb") as stream:
            magic = stream.read(4)
        if magic not in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
            return False, "missing TIFF/BigTIFF magic"
        if path.stat().st_size < 8:
            return False, "file is too small to be a valid TIFF"
        return True, None
    except Exception as exc:
        return False, str(exc)


def validate_library(index_path: str = "library/index.yaml") -> dict[str, Any]:
    """Check registered local files, QML XML, and basic dataset integrity."""
    try:
        index = _load_index(index_path)
    except Exception as exc:
        return {"ok": False, "checked_count": 0, "valid_count": 0, "quality": "unavailable", "issues": [str(exc)]}
    backend = _import_gdal()
    qgis = None if backend else _import_qgis()
    issues: list[dict[str, Any]] = []
    checked = valid = 0
    hashes = {}
    for entry in index["entries"]:
        if not isinstance(entry, dict) or entry.get("template") is True or entry.get("enabled", True) is False:
            continue
        if entry.get("resource_type") == "online_basemap":
            continue
        checked += 1
        entry_id = entry.get("id")
        rel_path = entry.get("path")
        path = _resolve(rel_path) if rel_path else None
        entry_issues: list[str] = []
        if path is None or not path.is_file():
            entry_issues.append(f"data file missing: {rel_path}")
        else:
            if entry.get("output_sha256"):
                if path not in hashes:
                    hashes[path] = _sha256(path)
                if hashes[path] != entry["output_sha256"]:
                    entry_issues.append("数据文件哈希变化")
            ext = path.suffix.casefold()
            if ext == ".gpkg":
                good, reason = _is_geopackage(path)
                if not good:
                    entry_issues.append(f"GeoPackage check failed: {reason}")
                elif entry.get("layer_name"):
                    try:
                        with closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as db:
                            names = {row[0] for row in db.execute("SELECT table_name FROM gpkg_contents")}
                        if entry["layer_name"] not in names:
                            entry_issues.append(f"layer not found in GeoPackage: {entry['layer_name']}")
                    except Exception as exc:
                        entry_issues.append(f"cannot inspect GeoPackage layers: {exc}")
            elif ext in (".tif", ".tiff"):
                good, reason = _is_tiff(path)
                if not good:
                    entry_issues.append(f"GeoTIFF check failed: {reason}")
            else:
                entry_issues.append(f"unsupported indexed output format: {ext}")
            if backend and not entry_issues:
                try:
                    gdal, ogr, _osr = backend
                    if ext == ".gpkg" and ogr.Open(str(path), 0) is None:
                        entry_issues.append("GDAL/OGR cannot load GeoPackage")
                    elif ext in (".tif", ".tiff"):
                        ds = gdal.Open(str(path), gdal.GA_ReadOnly)
                        if ds is None or ds.RasterCount < 1:
                            entry_issues.append("GDAL cannot load raster or raster has no bands")
                        ds = None
                except Exception as exc:
                    entry_issues.append(f"GIS backend load check failed: {exc}")
            elif qgis and not entry_issues:
                try:
                    layer = qgis["QgsVectorLayer"](str(path), path.stem, "ogr") if ext == ".gpkg" else qgis["QgsRasterLayer"](str(path), path.stem)
                    if not layer.isValid():
                        entry_issues.append("PyQGIS cannot load dataset")
                    del layer
                except Exception as exc:
                    entry_issues.append(f"PyQGIS load check failed: {exc}")
        qml_value = entry.get("default_qml")
        if qml_value:
            qml = _resolve(qml_value)
            if not qml.is_file():
                entry_issues.append(f"QML file missing: {qml_value}")
            else:
                try:
                    root = ET.parse(qml).getroot()
                    if root.tag.rsplit("}", 1)[-1].casefold() != "qgis":
                        entry_issues.append("QML root element is not <qgis>")
                except Exception as exc:
                    entry_issues.append(f"QML parse failed: {exc}")
        if entry_issues:
            issues.append({"id": entry_id, "name": entry.get("name"), "issues": entry_issues})
        else:
            valid += 1
    quality = "full" if backend or qgis else "basic_no_gdal_qgis"
    return {"ok": not issues, "checked_count": checked, "valid_count": valid,
            "quality": quality, "issues": issues}


__all__ = ["LibraryError", "query_library", "ingest_from_inbox", "validate_library"]


