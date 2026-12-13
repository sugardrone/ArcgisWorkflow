"""Order-scoped checkpoints. QGIS operations must be serialized per order."""
from pathlib import Path
from datetime import datetime, timezone
import json
from .library_manager import _write_index, _sha256
from .data_preflight import inspect_sources

IDS = "MainMapFrame MapTitle MapSubtitle MainLegend MainScaleBar MainNorthArrow DataSource".split()


def _require(value, message):
    if not value:
        raise RuntimeError(message)


def check_connection(ping, diagnosis):
    match = next((c for c in diagnosis.get("checks", []) if c["name"] == "version_match"), {})
    d = match.get("detail", {})
    _require(ping.get("pong") is True and diagnosis.get("status") == "healthy" and
             match.get("status") == "ok" and d.get("plugin") == d.get("server") == "0.16.0",
             "MCP 连接或版本检查未通过")


def _root(layout):
    p = Path(layout.project().fileName()).resolve()
    _require(p.suffix.lower()==".qgz" and p.is_file() and (p.parent/"work.gpkg").is_file()
             and p.parent != Path(__file__).resolve().parents[1]/"templates", "必须使用订单工程副本")
    return p.parent


def _record(root, state, step, **values):
    state.update(values, step=step, updated=datetime.now(timezone.utc).isoformat())
    log = root/"processing_log.json"
    history = json.loads(log.read_text(encoding="utf8")) if log.exists() else []
    history.append(dict(step=step, time=state["updated"], detail=values))
    _write_index(log, history)
    _write_index(root/"task_state.json", state)
    return state


def start(layout, specification, sources, **options):
    root = _root(layout)
    _require(specification.get("confirmed") is True, "请先确认规格")
    state = _record(root, {}, "checking")
    _write_index(root/"specification.yaml", specification)
    _write_index(root/"data_sources.json", sources)
    report = inspect_sources(sources, specification["target_epsg"], **options)
    _write_index(root/"preflight.json", report)
    files = ["specification.yaml", "data_sources.json", "preflight.json"]
    return _record(root, state, "preflight" if report["ok"] else "blocked",
                   inputs={r["path"]:r["sha256"] for r in report["datasets"]},
                   manifests={f:_sha256(root/f) for f in files}, errors=report["errors"])


def _layout(layout):
    from qgis.core import QgsLayoutItemMap, QgsLayoutItemLabel
    ids = [i.id() for i in layout.items() if hasattr(i,"id")]
    for key in IDS:
        _require(ids.count(key)==1, "布局 ID 缺失或重复: "+key)
    frame = layout.itemById("MainMapFrame")
    _require(isinstance(frame, QgsLayoutItemMap) and not frame.extent().isEmpty(), "主图框异常")
    _require(layout.itemById("MainScaleBar").linkedMap()==frame, "比例尺未绑定主图框")
    for key in ("MapTitle","MapSubtitle","DataSource"):
        _require(isinstance(layout.itemById(key), QgsLayoutItemLabel), "标签类型错误："+key)
    _require(all(l.isValid() and not getattr(l,"isEditable",lambda:False)()
                 for l in layout.project().mapLayers().values()), "存在失效或编辑中的图层")


def _snapshot(layout):
    import hashlib
    root = _root(layout)
    project = layout.project()
    _require(not project.isDirty(), "工程已修改，请先保存副本再复检")
    _layout(layout)
    values = []
    for item in layout.items():
        if not hasattr(item,"id") or not item.id():
            continue
        if item.id() not in ("MainMapFrame","MapTitle","MapSubtitle","DataSource"): continue
        values.append((item.id(), item.isVisible(), [round(item.pos().x(),3),round(item.pos().y(),3)],
                       item.text() if callable(getattr(item,"text",None)) else "",
                       item.extent().toString(6) if item.id()=="MainMapFrame" else ""))
    fingerprint = json.dumps(sorted(values)).encode()
    files = [Path(project.fileName()), root/"work.gpkg"]
    for layer in project.mapLayers().values():
        if layer.providerType() in ("ogr","gdal"):
            files.append(Path(layer.source().split("|")[0]))
    return dict(layout=layout.name(), layout_hash=hashlib.sha256(fingerprint).hexdigest(),
                files={str(p):_sha256(p) for p in set(files)})


def resume(layout):
    root = _root(layout)
    state = json.loads((root/"task_state.json").read_text(encoding="utf8"))
    for f,h in state.get("manifests",{}).items():
        _require(_sha256(root/f)==h, "规格或预检记录变化，请重新预检")
    for f,h in state.get("inputs",{}).items():
        _require(_sha256(Path(f))==h, "输入变化，请重新预检")
    if state.get("snapshot"):
        current = _snapshot(layout)
        for f in state["snapshot"]["files"]:
            if f not in current["files"]:
                current["files"][f] = _sha256(Path(f))
        _require(current==state["snapshot"], "工程或布局变化，请重新诊断")
    if state.get("preview"):
        _require(_sha256(Path(state["preview"]))==state["preview_hash"], "预览变化，请重新预览")
    for f,h in state.get("products",{}).items():
        _require(_sha256(Path(f))==h, "成品变动，请重新导出")
    return state


def checkpoint(layout, algorithm, parameters, outputs):
    """Record a completed, saved analysis step and its verified outputs."""
    root = _root(layout)
    old = json.loads((root/"task_state.json").read_text(encoding="utf8"))
    _require(old["step"] in ("preflight", "analysis"), "请先完成预检")
    state = {k:old[k] for k in ("inputs","manifests")}
    _record(root,state,"checking_outputs")
    resume(layout)
    paths = [Path(f).resolve() for f in outputs]
    _require(algorithm and paths and all(root in p.parents and p.is_file() and p.stat().st_size for p in paths),
             "分析输出缺失或不在订单目录")
    snapshot = _snapshot(layout)
    snapshot["files"].update({str(p):_sha256(p) for p in paths})
    return _record(root,state,"analysis",algorithm=algorithm,parameters=parameters,snapshot=snapshot)


def diagnostics(layout, evidence, passed, processing):
    root = _root(layout)
    old = json.loads((root/"task_state.json").read_text(encoding="utf8"))
    state = {k:old[k] for k in ("inputs","manifests")}
    _require(json.loads((root/"preflight.json").read_text(encoding="utf8"))["ok"], "预检未通过")
    _record(root,state,"rechecking")
    resume(layout)
    _require(evidence and processing, "必须提供注记诊断结果与处理记录")
    return _record(root,state,"diagnosed" if passed is True else "blocked",
                   snapshot=_snapshot(layout), diagnostics=evidence, processing=processing)


def delivery_dpi(layout):
    value = int(layout.customProperty("arcgisworkflow/delivery_dpi", 300))
    _require(value in (300, 600), "无效的成图分辨率")
    return value


def permit(layout, destination, dpi, fmt):
    root = _root(layout)
    _require(dpi in (100, delivery_dpi(layout)), "DPI 与当前母版不符")
    state = resume(layout)
    folder = root/("previews" if dpi==100 else "exports")
    _require(destination.resolve().parent==folder and not destination.exists(), "输出目录不符或文件已存在")
    if dpi==100:
        _require(fmt=="PNG" and state["step"]=="diagnosed", "请先完成注记诊断，预览仅允许 PNG")
    else:
        _require(state["step"] in ("approved","exported") and state.get("preview_hash"), "未通过视觉复核")
    return state


def exported(layout, state, destination, dpi):
    root = _root(layout)
    if dpi==100:
        return _record(root,state,"preview",preview=str(destination),preview_hash=_sha256(destination))
    products = dict(state.get("products",{}))
    products[str(destination)] = _sha256(destination)
    result = _record(root,state,"exported",products=products)
    from .order_review import record_review
    record_review(root)
    return result


def review(layout, checks, note):
    root = _root(layout)
    state = resume(layout)
    _require(state["step"]=="preview" and note.strip(), "必须查看本轮预览并记录意见")
    ok = all(checks.get(k) is True for k in ("legend","extent","labels","title","scale","north"))
    _write_index(root/"quality_report.json",dict(checks=checks,note=note,passed=ok,
                 preview_hash=state["preview_hash"],diagnostics=state["diagnostics"]))
    return _record(root,state,"approved" if ok else "blocked",review=note,checks=checks)




