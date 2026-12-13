"""Run with QGIS Python from workspace root. Synthetic fixtures only."""
from pathlib import Path
import sys, os, json, shutil, uuid, logging
from unittest.mock import patch
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
os.environ["QT_QPA_PLATFORM"]="windows"
from qgis.core import QgsApplication,QgsProject,QgsVectorLayer,QgsRectangle
from osgeo import ogr,gdal,osr
from scripts import library_manager as lib, quality_checker as qc, workspace_utils as ws, cartography_engine as ce
app=QgsApplication([],False)
app.initQgis()
logging.disable(logging.ERROR)
gdal.UseExceptions()
ogr.UseExceptions()
base=root/"derived"/("qa_"+uuid.uuid4().hex[:8])
box=base/"_inbox"
box.mkdir(parents=True)
idx=base/"index.yaml"
idx.write_text('{"entries":[]}')
print(base,flush=True)
def ingest():
    return lib.ingest_from_inbox(box,idx)
def reject(fn,expected):
    try: fn()
    except Exception as e:
        assert expected in str(e),str(e)
        return
    raise AssertionError(expected)
s=osr.SpatialReference()
s.ImportFromEPSG(4326)
ds=ogr.GetDriverByName("GPKG").CreateDataSource(str(box/"regions.gpkg"))
for i,name in enumerate(("admin","hydro")):
    layer=ds.CreateLayer(name,s,ogr.wkbPolygon)
    layer.CreateField(ogr.FieldDefn("code",ogr.OFTString))
    f=ogr.Feature(layer.GetLayerDefn())
    f["code"]="测试"
    x=110+i*3
    f.SetGeometry(ogr.CreateGeometryFromWkt(f"POLYGON(({x} 30,{x+1} 30,{x+1} 31,{x} 31,{x} 30))"))
    assert layer.CreateFeature(f)==0
f=layer=ds=None
ds=gdal.GetDriverByName("GTiff").Create(str(box/"regions.tif"),256,256,1,gdal.GDT_Byte)
ds.SetGeoTransform((110,1/256,0,31,0,-1/256))
ds.SetProjection(s.ExportToWkt())
ds.GetRasterBand(1).Fill(28)
ds=None
with patch.object(lib,"_write_index",side_effect=OSError("mock write")):
    r=ingest()
    assert len(r["errors"])==2 and not list((base/"vectors").glob("*.gpkg")) and not list((base/"rasters").glob("*.tif")),r
lock=idx.with_suffix(".ingest.lock")
lock.touch()
assert not ingest()["ok"]
lock.unlink()
r=ingest()
assert not r["warnings"] and r["ok"] and len(r["processed"])==2,r
rows=lib.query_library(index_path=idx)
assert len(rows)==3 and lib.validate_library(idx)["ok"],rows
v=lib.query_library(category="admin",bbox=[110,30,111,31],index_path=idx)[0]
assert len(lib.query_library(bbox=[113,30,114,31],index_path=idx))==1
t=next(x for x in rows if x["resource_type"]=="local_raster")
assert gdal.Open(t["file_path"]).RasterCount==1
src=next((box/"archive").glob("*/regions.gpkg"))
shutil.copy2(src,box/src.name)
assert len(ingest()["skipped"])==1
shutil.copy2(src,box/src.name)
mus=Path(v["file_path"])
hidden=mus.with_suffix(".hold")
mus.rename(hidden)
assert not ingest()["ok"] and (box/src.name).is_file()
hidden.rename(mus)
assert len(ingest()["skipped"])==1
reject(lambda:qc.check_connection({"pong":True},{"status":"healthy","checks":[]}),"MCP")
print("PASS ingestion, lock, rollback, 3 records, bbox, duplicate, RTree, overviews",flush=True)
with patch.object(Path,"is_file",return_value=True),patch.object(Path,"iterdir",return_value=[Path("a.dbf"),Path("a.tif")]):
    assert lib._bundle(Path("a.shp"))==[Path("a.shp"),Path("a.dbf")]
with patch.object(ws,"_initialize_gpkg",side_effect=RuntimeError("rollback")):
    reject(lambda:ws.clone_project("templates/standard_A4.qgz","fail",base),"rollback")
assert not list(base.glob("*_fail"))
path=Path(ws.clone_project("templates/standard_A4.qgz","test",base))
order=path.parent
p=QgsProject.instance()
assert p.read(str(path))
layout=p.layoutManager().layoutByName("MainLayout")
a={"path":v["file_path"],"layer_name":"admin","key":"code","required_fields":["code"]}
b={"path":t["file_path"],"full_coverage":True}
spec={"confirmed":True,"target_epsg":4490}
assert qc.start(layout,spec,[a,b],metric=True)["step"]=="blocked"
assert qc.start(layout,spec,[a,b],bbox=[10,20,11,21])["step"]=="blocked"
assert qc.start(layout,spec,[a,b],bbox=[110,30,111,31])["step"]=="preflight"
vl=QgsVectorLayer(a["path"]+"|layername=admin","QA","ogr")
assert vl.isValid()
p.addMapLayer(vl)
legend=layout.itemById("MainLegend")
legend.setAutoUpdateModel(False)
legend.model().rootGroup().removeAllChildren()
legend.model().rootGroup().addLayer(vl)
legend.updateLegend()
layout.itemById("DataSource").setText("数据来源：模拟数据")
layout.itemById("MainMapFrame").zoomToExtent(QgsRectangle(109.8,29.8,111.2,31.2))
layout.itemById("MapTitle").setText("自动化制图流程测试")
assert p.write()
qc.checkpoint(layout,"fixture",{"extent":"test"},[order/"work.gpkg"])
assert qc.resume(layout)["step"]=="analysis"
def final():
    return ce.export_layout(layout,order/"exports","test",300)
reject(final,"视觉")
qc.diagnostics(layout,{"fixture":"no labels"},False,"fixture")
reject(lambda:ce.export_layout(layout,order/"previews","test"),"诊断")
qc.diagnostics(layout,{"fixture":"no labels"},True,"fixture")
ce.export_layout(layout,order/"previews","rejected")
assert qc.review(layout,{"legend":False},"模拟图例遮挡")["step"]=="blocked"
reject(final,"视觉")
qc.diagnostics(layout,{"fixture":"no labels"},True,"fixture")
preview=ce.export_layout(layout,order/"previews","test")
reject(final,"视觉")
print("PASS preflight, clone, blocked exports, preview",preview,flush=True)
assert p.read(str(path))
layout=p.layoutManager().layoutByName("MainLayout")
assert qc.resume(layout)["step"]=="preview"
checks=dict.fromkeys("legend extent labels title scale north".split(),True)
qc.review(layout,checks,"模拟复核，仅限隔离回归测试")
png=final()
pdf=ce.export_layout(layout,order/"exports","test",300,"PDF")
assert Path(pdf).read_bytes().startswith(b"%PDF") and Path(png).read_bytes().startswith(b"\x89PNG")
from qgis.PyQt.QtGui import QImage
for image,dpi in [(preview,100),(png,300)]:
    im=QImage(image)
    print(im.width(), im.height(), round(im.dotsPerMeterX()*.0254))
    assert not im.isNull() and abs(im.width()-297*dpi/25.4)<2 and round(im.dotsPerMeterX()*.0254)==dpi
assert qc.resume(layout)["step"]=="exported"
original = Path(preview).read_bytes()
Path(preview).write_bytes(b"changed")
reject(lambda:qc.resume(layout),"预览变化")
Path(preview).write_bytes(original)
p.clear()
print("PASS resume, simulated approval, PNG/PDF, tamper rejection",flush=True)



