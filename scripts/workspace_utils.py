"""Workspace isolation and vector export helpers for QGIS MCP execute_code.

PyQGIS imports are intentionally delayed until a QGIS operation is requested,
so this module can be syntax-checked by a regular Python interpreter.
"""

from __future__ import annotations

import logging
import re
import shutil
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

LOGGER = logging.getLogger(__name__)
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent


class WorkspaceError(RuntimeError):
    """Raised when a workspace operation cannot be completed safely."""


def _initialize_gpkg(path: Path) -> None:
    """Create a minimal, standards-based empty GeoPackage container."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(str(path)) as connection:
            connection.execute("PRAGMA application_id = 1196444487")  # ASCII GPKG
            connection.execute("PRAGMA user_version = 10300")
            connection.executescript(
                """
                CREATE TABLE gpkg_spatial_ref_sys (
                    srs_name TEXT NOT NULL,
                    srs_id INTEGER NOT NULL PRIMARY KEY,
                    organization TEXT NOT NULL,
                    organization_coordsys_id INTEGER NOT NULL,
                    definition TEXT NOT NULL,
                    description TEXT
                );
                CREATE TABLE gpkg_contents (
                    table_name TEXT NOT NULL PRIMARY KEY,
                    data_type TEXT NOT NULL,
                    identifier TEXT UNIQUE,
                    description TEXT NOT NULL DEFAULT '',
                    last_change DATETIME NOT NULL DEFAULT
                        (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE,
                    srs_id INTEGER,
                    FOREIGN KEY (srs_id) REFERENCES gpkg_spatial_ref_sys(srs_id)
                );
                CREATE TABLE gpkg_geometry_columns (
                    table_name TEXT NOT NULL,
                    column_name TEXT NOT NULL,
                    geometry_type_name TEXT NOT NULL,
                    srs_id INTEGER NOT NULL,
                    z TINYINT NOT NULL,
                    m TINYINT NOT NULL,
                    PRIMARY KEY (table_name, column_name),
                    FOREIGN KEY (table_name) REFERENCES gpkg_contents(table_name),
                    FOREIGN KEY (srs_id) REFERENCES gpkg_spatial_ref_sys(srs_id)
                );
                CREATE TABLE gpkg_tile_matrix_set (
                    table_name TEXT NOT NULL PRIMARY KEY,
                    srs_id INTEGER NOT NULL,
                    min_x DOUBLE NOT NULL, min_y DOUBLE NOT NULL,
                    max_x DOUBLE NOT NULL, max_y DOUBLE NOT NULL,
                    FOREIGN KEY (table_name) REFERENCES gpkg_contents(table_name),
                    FOREIGN KEY (srs_id) REFERENCES gpkg_spatial_ref_sys(srs_id)
                );
                CREATE TABLE gpkg_tile_matrix (
                    table_name TEXT NOT NULL,
                    zoom_level INTEGER NOT NULL,
                    matrix_width INTEGER NOT NULL,
                    matrix_height INTEGER NOT NULL,
                    tile_width INTEGER NOT NULL,
                    tile_height INTEGER NOT NULL,
                    pixel_x_size DOUBLE NOT NULL,
                    pixel_y_size DOUBLE NOT NULL,
                    PRIMARY KEY (table_name, zoom_level),
                    FOREIGN KEY (table_name) REFERENCES gpkg_contents(table_name)
                );
                INSERT INTO gpkg_spatial_ref_sys VALUES
                    ('Undefined Cartesian SRS', -1, 'NONE', -1, 'undefined', 'undefined Cartesian coordinate reference system'),
                    ('Undefined Geographic SRS', 0, 'NONE', 0, 'undefined', 'undefined geographic coordinate reference system'),
                    ('WGS 84 geodetic', 4326, 'EPSG', 4326,
                     'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]]',
                     'longitude/latitude coordinates in decimal degrees on the WGS 84 spheroid');
                """
            )
    except Exception as exc:
        LOGGER.exception("Failed to initialize GeoPackage: %s", path)
        raise WorkspaceError(f"无法初始化 GeoPackage：{path}: {exc}") from exc


def _workspace_path(value: str | Path) -> Path:
    """Resolve relative paths from this workspace, not QGIS's process CWD."""
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = WORKSPACE_ROOT / path
    return path.resolve()


def clone_project(
    template_qgz: str | Path,
    project_name: str,
    base_dir: str | Path = "projects",
) -> str:
    """Clone a QGIS `.qgz` template into a new dated, isolated order workspace.

    Creates `<base_dir>/YYYYMMDD_<project_name>/`, a valid empty `work.gpkg`
    and an `exports/` directory. Existing order directories are never reused.
    Returns the absolute path of the cloned `.qgz` file.
    """
    try:
        template = _workspace_path(template_qgz)
        if not template.is_file() or template.suffix.lower() != ".qgz":
            raise ValueError(f"母版必须是存在的 .qgz 文件：{template}")
        safe_name = str(project_name).strip()
        if not safe_name or safe_name in {".", ".."} or re.search(r'[<>:"/\\|?*\x00-\x1f]', safe_name):
            raise ValueError("project_name 不能为空，也不能包含路径分隔符或 Windows 非法字符")

        base = _workspace_path(base_dir)
        order_dir = base / f"{date.today():%Y%m%d}_{safe_name}"
        if order_dir.exists():
            raise FileExistsError(f"订单目录已存在，为防止覆盖拒绝继续：{order_dir}")

        order_dir.mkdir(parents=True, exist_ok=False)
        try:
            (order_dir / "exports").mkdir()
            (order_dir / "previews").mkdir()
            project_path = order_dir / f"{safe_name}.qgz"
            shutil.copy2(template, project_path)
            arrow = template.with_name("north_arrow.svg")
            if arrow.is_file():
                shutil.copy2(arrow, order_dir / arrow.name)
            if template.name == "academic_station.qgz":
                shutil.copyfile(template.with_name("work.gpkg"), order_dir / "work.gpkg")
            else:
                _initialize_gpkg(order_dir / "work.gpkg")
        except Exception:
            if order_dir.resolve().parent == base.resolve():
                for name in ("work.gpkg", "north_arrow.svg", safe_name+".qgz"):
                    (order_dir/name).unlink(missing_ok=True)
                for folder in ("exports","previews"):
                    if (order_dir/folder).is_dir():
                        (order_dir/folder).rmdir()
                order_dir.rmdir()
            raise
        return str(project_path.resolve())
    except Exception as exc:
        LOGGER.exception("Failed to clone project %r from %r", project_name, template_qgz)
        raise WorkspaceError(f"克隆 QGIS 工程失败：{exc}") from exc


def reproject_to_gpkg(
    layer_path: str | Path,
    output_gpkg: str | Path,
    layer_name: str,
    target_epsg: int = 4547,
) -> dict[str, Any]:
    """Write a vector layer to GeoPackage, transforming it to target EPSG.

    Geographic input is always transformed. Projected input with a different
    CRS is also transformed so the output has the requested, explicit CRS.
    The caller is responsible for choosing an appropriate local metric CRS.
    """
    try:
        from qgis.core import (
            QgsCoordinateReferenceSystem,
            QgsCoordinateTransform,
            QgsCoordinateTransformContext,
            QgsVectorFileWriter,
            QgsVectorLayer,
        )

        original_source = str(layer_path)
        source_file, separator, provider_options = original_source.partition("|")
        resolved_source = _workspace_path(source_file)
        source_path = str(resolved_source) + (separator + provider_options if separator else "")
        source = QgsVectorLayer(source_path, Path(source_path.split("|", 1)[0]).stem, "ogr")
        if not source.isValid():
            raise ValueError(f"无法打开矢量图层：{source_path}")
        source_crs = source.crs()
        if not source_crs.isValid():
            raise ValueError("输入图层 CRS 未定义或无效，必须先确认坐标系")

        target = QgsCoordinateReferenceSystem.fromEpsgId(int(target_epsg))
        if not target.isValid():
            raise ValueError(f"目标 EPSG 无效：{target_epsg}")
        if target.isGeographic():
            raise ValueError(f"目标 EPSG:{target_epsg} 是地理坐标系，不能用于平面度量")

        output = _workspace_path(output_gpkg)
        if output == resolved_source:
            raise ValueError("输出 GeoPackage 不能与输入数据源相同，避免覆盖原始数据")
        output.parent.mkdir(parents=True, exist_ok=True)
        name = str(layer_name).strip()
        if not name:
            raise ValueError("layer_name 不能为空")

        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = "GPKG"
        options.fileEncoding = "UTF-8"
        options.layerName = name
        if output.exists():
            options.actionOnExistingFile = QgsVectorFileWriter.CreateOrOverwriteLayer
        else:
            options.actionOnExistingFile = QgsVectorFileWriter.CreateOrOverwriteFile

        needs_transform = source_crs.isGeographic() or source_crs != target
        if needs_transform:
            options.ct = QgsCoordinateTransform(source_crs, target, QgsCoordinateTransformContext())
        error, message, written_path, written_layer = QgsVectorFileWriter.writeAsVectorFormatV3(
            source, str(output), QgsCoordinateTransformContext(), options
        )
        if error != QgsVectorFileWriter.NoError:
            raise RuntimeError(f"GeoPackage 写入失败 ({error}): {message}")

        check_uri = f"{written_path or output}|layername={written_layer or name}"
        check_layer = QgsVectorLayer(check_uri, name, "ogr")
        if not check_layer.isValid():
            raise RuntimeError(f"输出已写入但无法重新打开验证：{check_uri}")
        return {
            "path": str(output),
            "layer_name": name,
            "source_crs": source_crs.authid(),
            "target_crs": target.authid(),
            "reprojected": bool(needs_transform),
            "feature_count": int(check_layer.featureCount()),
        }
    except Exception as exc:
        LOGGER.exception("Failed to reproject %r to %r", layer_path, output_gpkg)
        raise WorkspaceError(f"矢量重投影/GeoPackage 写入失败：{exc}") from exc
