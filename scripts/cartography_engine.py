"""QGIS master-template injection, layout text, and export helpers."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

LOGGER = logging.getLogger(__name__)
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent


class CartographyError(RuntimeError):
    """Raised when a cartography operation fails or is ambiguous."""


def _workspace_path(value: str | Path) -> Path:
    """Resolve relative paths from this workspace, not QGIS's process CWD."""
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = WORKSPACE_ROOT / path
    return path.resolve()


def _resolve_project_layer(project: Any, layer_name: str) -> Any:
    matches = project.mapLayersByName(str(layer_name))
    if not matches:
        raise LookupError(f"工程中找不到图层：{layer_name}")
    if len(matches) > 1:
        raise LookupError(f"图层名称不唯一（{len(matches)} 个）：{layer_name}；请先在工程中消除重名")
    return matches[0]


def _style_ok(result: Any) -> bool:
    if isinstance(result, tuple) and result:
        return bool(result[-1])
    return bool(result)


def replace_layer_source(
    project: Any,
    layer_name: str,
    new_data_path: str | Path,
    qml_path: str | Path | None = None,
) -> dict[str, Any]:
    """Replace a master layer's source in place, preserving its project ID.

    Accepts GeoPackage vector sources and GeoTIFF rasters. For a GeoPackage
    with multiple tables, pass a QGIS URI such as
    `data.gpkg|layername=roads`. An optional QML is validated and applied.
    """
    try:
        from qgis.core import QgsDataProvider, QgsRasterLayer, QgsVectorLayer

        layer = _resolve_project_layer(project, layer_name)
        raw_uri = str(new_data_path)
        source_file, separator, provider_options = raw_uri.partition("|")
        path = _workspace_path(source_file)
        uri = str(path) + (separator + provider_options if separator else "")
        if not path.is_file():
            raise FileNotFoundError(f"新数据源不存在：{path}")
        suffix = path.suffix.lower()
        if suffix in {".tif", ".tiff"}:
            provider = "gdal"
            candidate = QgsRasterLayer(uri, layer.name(), provider)
        elif suffix == ".gpkg":
            provider = "ogr"
            candidate = QgsVectorLayer(uri, layer.name(), provider)
        else:
            raise ValueError(f"仅支持 GeoPackage (.gpkg) 和 GeoTIFF (.tif/.tiff)：{path}")
        if not candidate.isValid():
            raise ValueError(f"新数据源无法加载：{uri}；多图层 GPKG 请使用 |layername=表名")
        if candidate.type() != layer.type():
            raise TypeError("新数据源类型与母版目标图层类型不一致，拒绝替换")

        qml = _workspace_path(qml_path) if qml_path else None
        if qml is not None:
            if not qml.is_file() or qml.suffix.lower() != ".qml":
                raise FileNotFoundError(f"QML 样式不存在或扩展名错误：{qml}")
            style_result = candidate.loadNamedStyle(str(qml))
            if not _style_ok(style_result):
                raise ValueError(f"QML 样式加载失败：{qml}; result={style_result!r}")

        old_uri = layer.source()
        old_provider = layer.providerType()
        options = QgsDataProvider.ProviderOptions()
        layer.setDataSource(uri, layer.name(), provider, options)
        if not layer.isValid():
            layer.setDataSource(old_uri, layer.name(), old_provider, options)
            raise RuntimeError(f"替换后目标图层无效，已尝试恢复原数据源：{old_uri}")
        if qml is not None:
            style_result = layer.loadNamedStyle(str(qml))
            if not _style_ok(style_result):
                layer.setDataSource(old_uri, layer.name(), old_provider, options)
                raise RuntimeError(f"目标图层套用 QML 失败，已尝试恢复原数据源：{qml}")

        layer.triggerRepaint()
        for layout in project.layoutManager().layouts():
            for item in layout.items():
                if "legend" in type(item).__name__.lower() and callable(getattr(item, "refresh", None)):
                    item.refresh()
        return {
            "layer_id": layer.id(),
            "layer_name": layer.name(),
            "source": layer.source(),
            "provider": provider,
            "style_loaded": qml is not None,
        }
    except Exception as exc:
        LOGGER.exception("Failed to replace source for layer %r", layer_name)
        raise CartographyError(f"替换图层数据源失败：{exc}") from exc


def _target_layers(project: Any, map_item: Any, target_ref: Any) -> list[Any]:
    if target_ref is not None:
        if not isinstance(target_ref, str):
            if not target_ref.isValid():
                raise ValueError("__target_layer__ 指向无效图层")
            return [target_ref]
        candidate = project.mapLayer(target_ref)
        if candidate is None:
            matches = project.mapLayersByName(target_ref)
            if len(matches) != 1:
                raise LookupError(f"__target_layer__ 无法唯一解析：{target_ref}")
            candidate = matches[0]
        return [candidate]

    current = list(map_item.layers()) if callable(getattr(map_item, "layers", None)) else []
    return [layer for layer in current if layer is not None and layer.isValid()]


def _fit_map_item(map_item: Any, layers: list[Any], project: Any) -> bool:
    from qgis.core import QgsCoordinateTransform, QgsRectangle

    if not layers:
        return False
    map_crs = map_item.crs()
    combined = None
    for layer in layers:
        extent = layer.extent()
        if layer.crs() != map_crs:
            transform = QgsCoordinateTransform(layer.crs(), map_crs, project.transformContext())
            extent = transform.transformBoundingBox(extent)
        if combined is None:
            combined = QgsRectangle(extent)
        else:
            combined.combineExtentWith(extent)
    if combined is None or combined.isEmpty():
        return False
    margin = max(combined.width(), combined.height()) * 0.05
    if margin <= 0:
        margin = 1.0
    combined = QgsRectangle(
        combined.xMinimum() - margin,
        combined.yMinimum() - margin,
        combined.xMaximum() + margin,
        combined.yMaximum() + margin,
    )
    map_item.zoomToExtent(combined)
    return True


def update_layout_labels(layout: Any, text_dict: dict[str, Any]) -> dict[str, Any]:
    """Update layout labels by item ID and fit map items to a target layer.

    Reserved key `__target_layer__` may contain a project layer ID, unique
    layer name, or QgsMapLayer object; it is not treated as label text. When
    omitted, each map item is fitted to its current map-layer set.
    """
    try:
        from qgis.core import QgsLayoutItemMap, QgsProject

        texts = dict(text_dict or {})
        target_ref = texts.pop("__target_layer__", None)
        items = list(layout.items())
        by_id = {str(item.id()): item for item in items if callable(getattr(item, "id", None)) and item.id()}
        updated: list[str] = []
        if set(texts) - set(by_id):
            raise LookupError(f"缺少布局标签：{set(texts)-set(by_id)}")
        missing: list[str] = []
        for item_id, value in texts.items():
            item = by_id.get(str(item_id))
            if item is None:
                missing.append(str(item_id))
                continue
            setter = getattr(item, "setText", None)
            if not callable(setter):
                raise TypeError(f"布局元素 {item_id!r} 不支持 setText()，请确认其为标签元素")
            setter(str(value))
            updated.append(str(item_id))

        project_getter = getattr(layout, "project", None)
        project = project_getter() if callable(project_getter) else None
        if project is None:
            project = QgsProject.instance()
        map_results: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, QgsLayoutItemMap) or item.id() == "DetailMap":
                continue
            layers = _target_layers(project, item, target_ref)
            map_results.append({"map_id": item.id(), "extent_refreshed": _fit_map_item(item, layers, project)})
        return {"updated_ids": updated, "missing_ids": missing, "maps": map_results}
    except Exception as exc:
        LOGGER.exception("Failed to update layout labels")
        raise CartographyError(f"更新打印布局文字/范围失败：{exc}") from exc


def export_layout(
    layout: Any,
    out_dir: str | Path,
    filename: str,
    dpi: int = 100,
    fmt: str = "PNG",
) -> str:
    """Export the 100 DPI preview or the approved layout resolution."""
    try:
        from qgis.core import QgsLayoutExporter

        dpi = int(dpi)
        format_name = str(fmt).strip().upper()
        if format_name not in {"PNG", "PDF"}:
            raise ValueError("fmt 仅支持 PNG 或 PDF")
        raw_name = Path(str(filename)).name
        stem = Path(raw_name).stem
        stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .")
        if not stem:
            raise ValueError("filename 不能为空")
        output_dir = _workspace_path(out_dir)
        destination = output_dir / f"{stem}.{format_name.lower()}"
        from scripts import quality_checker as qc
        checkpoint = qc.permit(layout, destination, dpi, format_name)
        output_dir.mkdir(parents=True, exist_ok=True)

        exporter = QgsLayoutExporter(layout)
        if format_name == "PNG" and layout.pageCollection().pageCount()==1:
            from qgis.PyQt.QtCore import QSize
            page_size = layout.pageCollection().page(0).pageSize()
            size = QSize(round(page_size.width()*dpi/25.4), round(page_size.height()*dpi/25.4))
            image = exporter.renderPageToImage(0, imageSize=size, dpi=dpi)
            image.setDotsPerMeterX(round(dpi/0.0254))
            image.setDotsPerMeterY(round(dpi/0.0254))
            if image.isNull() or not image.save(str(destination), "PNG"):
                raise RuntimeError("PNG 渲染或写入失败")
            result = QgsLayoutExporter.Success
        elif format_name == "PNG":
            settings = QgsLayoutExporter.ImageExportSettings()
            settings.exportMetadata = False
            settings.dpi = dpi
            result = exporter.exportToImage(str(destination), settings)
        else:
            settings = QgsLayoutExporter.PdfExportSettings()
            settings.dpi = dpi
            if dpi == 600:
                from qgis.core import Qgis
                settings.rasterizeWholeImage = False
                settings.forceVectorOutput = True
                settings.textRenderFormat = Qgis.TextRenderFormat.AlwaysText
            result = exporter.exportToPdf(str(destination), settings)
        if result != QgsLayoutExporter.Success:
            raise RuntimeError(f"QGIS 导出失败，状态码：{result}")
        if not destination.is_file() or destination.stat().st_size <= 0:
            raise RuntimeError(f"QGIS 返回成功但导出文件不存在/为空：{destination}")
        qc.exported(layout, checkpoint, destination, dpi)
        return str(destination)
    except Exception as exc:
        LOGGER.exception("Failed to export layout %r", filename)
        raise CartographyError(f"打印布局导出失败：{exc}") from exc


def export_delivery(layout: Any, out_dir: str | Path, filename: str) -> dict[str, str]:
    """Export a matched PNG and PDF pair from a single approved layout."""
    from scripts.quality_checker import delivery_dpi
    dpi = delivery_dpi(layout)
    result = {}
    for fmt in ("PNG", "PDF"):
        result[fmt] = export_layout(layout, out_dir, filename, dpi, fmt)
    return result

